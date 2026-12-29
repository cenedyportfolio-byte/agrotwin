"""Copies of a flight's maps cut along the field outline (the green line on the
field map), for making datasets: what lies outside the field is left out.

    <the flight's maps>/Cropped_Detailed/RGB_Detailed.tif, NIR_Detailed.tif, NDVI_Detailed.tif, ...
    <the flight's maps>/Cropped_Quick/RGB_Quick.tif, NDVI_Quick.tif, ...
    each folder also has boundary.geojson, the line they were cut along

The full maps are only read: the field map, its tiles and the crop-health
shares stay as they are. The copies are not registered as survey assets, so
nothing that looks for "the flight's orthophoto" can pick a cut one.

The line is the flight's own outline (survey_service.flight_outline): around
its photo positions and its ground targets, or the flight plan's area when the
field has one. A pixel is kept when its centre is inside. Pixels are copied,
not resampled: same values, size and position as in the full map. Outside the
line there is no data: transparent in RGB, the file's "no data" value (0, NaN
or -9999) in the others.
"""

from __future__ import annotations

import io
import json
import logging
import math
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.services import progress, results_service, storage_service
from app.services.survey_service import flight_outline

log = logging.getLogger(__name__)

# the maps a folder's copies are made from, by SurveyAsset.source
SOURCES = {
    "detailed": ("photogrammetry_odm", "photogrammetry_gpu"),
    "quick": ("direct_georeferencing",),
}
WORD = {"detailed": "Detailed", "quick": "Quick"}  # in the folder's and the files' names
# SurveyAsset.asset_type -> the copy's name, in the order they are listed
LAYERS = {
    "orthomosaic": "RGB",
    "band_green": "GREEN",
    "band_red": "RED",
    "band_red_edge": "RED_EDGE",
    "band_nir": "NIR",
    "ndvi": "NDVI",
    "ndre": "NDRE",
    "gndvi": "GNDVI",
    "false_color": "FALSE_COLOR",
    "dsm": "DSM",
    "dtm": "DTM",
}
BOUNDARY_FILE = "boundary.geojson"
PREVIEW_PX = 900  # the long side of a copy's preview picture
STRIP_ROWS = 1024  # rows read at a time: two rows of 512-pixel tiles


class CropIncomplete(Exception):
    """Some maps could not be cropped (a file that cannot be read, a full disk);
    the message names them, `detail` has the errors. The others are in place."""

    def __init__(self, message: str, detail: str):
        super().__init__(message)
        self.detail = detail


@dataclass(frozen=True)
class CroppedFile:
    kind: str  # detailed | quick
    layer: str  # RGB, NIR, NDVI, ...
    path: Path


def folder(survey: models.Survey, kind: str) -> Path:
    return results_service.outputs_dir(survey) / f"Cropped_{WORD[kind]}"


def _file_name(layer: str, kind: str) -> str:
    return f"{layer}_{WORD[kind]}.tif"


def cropped_files(survey: models.Survey) -> list[CroppedFile]:
    """The flight's cropped maps on disk."""
    found = []
    for kind in SOURCES:
        here = folder(survey, kind)
        found += [CroppedFile(kind, layer, here / _file_name(layer, kind)) for layer in LAYERS.values()
                  if (here / _file_name(layer, kind)).is_file()]
    return found


def full_maps(db: Session, survey: models.Survey, sources: tuple[str, ...]) -> dict[str, Path]:
    """Layer name -> GeoTIFF of the flight's full maps with one of these SurveyAsset.source."""
    rows = (
        db.query(models.SurveyAsset)
        .filter(models.SurveyAsset.survey_id == survey.id, models.SurveyAsset.source.in_(sources),
                models.SurveyAsset.asset_type.in_(LAYERS))
        .order_by(models.SurveyAsset.created_at)
        .all()
    )
    by_type = {a.asset_type: a.path for a in rows if (a.format or "").lower() in ("tif", "tiff") and a.path.is_file()}
    return {name: by_type[t] for t, name in LAYERS.items() if t in by_type}


# ---------------------------------------------------------------------------
# cutting one map
# ---------------------------------------------------------------------------


def pixel_outline(src, outline: dict):
    """The outline (GeoJSON, longitude/latitude) in the raster's pixel
    coordinates: also right for a map that was turned a little onto surveyed
    points (gcp_correction_service)."""
    from rasterio.warp import transform_geom
    from shapely.geometry import shape
    from shapely.ops import transform

    to_pixel = ~src.transform
    return transform(lambda x, y, z=None: to_pixel * (x, y), shape(transform_geom("EPSG:4326", src.crs, outline)))


def crop_raster(source: Path, target: Path, outline: dict, rgb: bool = False) -> bool:
    """Writes the part of `source` inside `outline` to `target`. `rgb`: a colour
    picture, given a transparency band if it has none. False (and no file)
    when the map has nothing inside the outline."""
    import rasterio
    from rasterio.enums import ColorInterp
    from rasterio.features import geometry_mask
    from rasterio.windows import Window

    with rasterio.open(source) as src:
        line = pixel_outline(src, outline)
        x0, y0, x1, y1 = line.bounds
        c0, r0 = max(0, math.floor(x0)), max(0, math.floor(y0))
        c1, r1 = min(src.width, math.ceil(x1)), min(src.height, math.ceil(y1))
        if c1 <= c0 or r1 <= r0:
            return False
        width, height = c1 - c0, r1 - r0

        dtype = src.dtypes[0]
        is_float = np.issubdtype(np.dtype(dtype), np.floating)
        add_alpha = rgb and src.count == 3
        has_alpha = add_alpha or ColorInterp.alpha in src.colorinterp
        nodata = None if has_alpha else src.nodata if src.nodata is not None else (-9999.0 if is_float else 0)
        empty = 0 if nodata is None else nodata
        profile = dict(
            driver="GTiff", width=width, height=height, count=src.count + add_alpha, dtype=dtype, crs=src.crs,
            transform=src.transform * rasterio.Affine.translation(c0, r0), nodata=nodata,
            tiled=True, blockxsize=512, blockysize=512, interleave="pixel" if src.count > 1 else "band",
            compress="deflate", predictor=3 if is_float else 2, num_threads="ALL_CPUS", BIGTIFF="IF_SAFER",
        )
        if src.count + add_alpha >= 3:
            profile["photometric"] = "RGB"
        any_data = False
        with rasterio.open(target, "w", **profile) as dst:
            if has_alpha:
                dst.colorinterp = (*src.colorinterp[:3], ColorInterp.alpha)
            dst.scales = (*src.scales, *([1.0] * add_alpha))
            dst.offsets = (*src.offsets, *([0.0] * add_alpha))
            for i, text in enumerate(src.descriptions, 1):
                if text:
                    dst.set_band_description(i, text)
            for top in range(0, height, STRIP_ROWS):
                rows = min(STRIP_ROWS, height - top)
                inside = geometry_mask([line], (rows, width), rasterio.Affine.translation(c0, r0 + top), invert=True)
                data = src.read(window=Window(c0, r0 + top, width, rows))
                if add_alpha:  # a pixel with no photo is the map's "no data" value in all three colours
                    seen = (data != (src.nodata or 0)).any(axis=0)
                    data = np.concatenate([data, np.where(seen, 255, 0).astype(dtype)[None]])
                data[:, ~inside] = empty
                if not any_data:
                    real = data[-1] > 0 if has_alpha else np.isfinite(data[0]) & (data[0] != empty)
                    any_data = bool(real.any())
                dst.write(data, window=Window(0, top, width, rows))
                progress.report(top + rows, height, "rows")
    if not any_data:
        target.unlink()
    return any_data


# ---------------------------------------------------------------------------
# looking at the copies, and taking them away
# ---------------------------------------------------------------------------


def preview(survey_id: str, file: CroppedFile) -> Path:
    """A small picture (WebP) of the copy, in the colours its layer has in the
    app and transparent outside the line. Kept in the cache: crop_survey makes
    it with the copy; it is made here when it is not there."""
    # with the copy's time in its name: the picture of an earlier copy is never taken for this one's
    path = settings.asset_previews_cache_dir / f"cropped_{survey_id}_{file.path.stem}_{int(file.path.stat().st_mtime)}.webp"
    if not path.exists():
        storage_service.write_atomic(path, small_picture(file.path, file.layer, PREVIEW_PX))
    return path


def small_picture(path: Path, layer: str, size_px: int) -> bytes:
    """The whole map as a WebP of `size_px` on its long side, in the colours its
    layer has in the app; a layer the app doesn't know is shown as it is."""
    import rasterio
    from PIL import Image
    from rasterio.enums import Resampling

    from app.services.orthomosaic_service import to_display

    with rasterio.open(path, num_threads="ALL_CPUS") as src:
        shrink = min(1.0, size_px / max(src.width, src.height))
        size = max(1, round(src.height * shrink)), max(1, round(src.width * shrink))
        bands = list(src.indexes)[:3]
        data = src.read(bands, out_shape=(len(bands), *size), resampling=Resampling.average, masked=True)
        dtype = src.dtypes[0]
    asset_type = next((t for t, name in LAYERS.items() if name == layer), "orthomosaic")
    picture = to_display(data.filled(0).astype(np.float32), ~np.ma.getmaskarray(data)[0],
                         "dsm" if asset_type == "dtm" else asset_type, dtype)  # both are heights
    out = io.BytesIO()
    Image.fromarray(picture).save(out, "WEBP", quality=80)
    return out.getvalue()


def archive_files(survey: models.Survey) -> list[tuple[str, Path]]:
    """What a ZIP of all the flight's copies holds: the name in the ZIP and the
    file. All in one folder named after the flight, so that several flights can
    be unpacked in one place. The small files come first: a browser shows the
    download when the first bytes arrive, and a big map is read once before it
    is sent."""
    maps = [f.path for f in cropped_files(survey)]
    lines = [line for here in dict.fromkeys(p.parent for p in maps) if (line := here / BOUNDARY_FILE).is_file()]
    return [(f"{results_service.label(survey)}/{p.parent.name}/{p.name}", p) for p in (*lines, *maps)]


# ---------------------------------------------------------------------------
# a flight's copies
# ---------------------------------------------------------------------------


def _put_in_place(made: Path, here: Path) -> None:
    """Moves the new copies over the old ones. Nothing else in the folder is
    touched: labels or notes somebody keeps next to the pictures stay."""
    here.mkdir(parents=True, exist_ok=True)
    for path in list(made.iterdir()):
        for old in (f"{path.name}.aux.xml", f"{path.name}.ovr"):  # what QGIS worked out from the old picture
            (here / old).unlink(missing_ok=True)
        os.replace(path, here / path.name)


def _renew_previews(survey_id: str, files: list[CroppedFile]) -> None:
    for file in files:
        try:
            for old in settings.asset_previews_cache_dir.glob(f"cropped_{survey_id}_{file.path.stem}_*.webp"):
                old.unlink(missing_ok=True)
            preview(survey_id, file)
        except Exception as exc:  # the copy itself is fine; the picture is tried again when it is looked at
            log.warning("crop: no preview of %s: %s", file.path, exc)


def crop_survey(db: Session, survey: models.Survey) -> list[CroppedFile]:
    """Makes (again) the cropped copies of all the flight's maps, quick and
    detailed along the same line, and returns them. [] without an outline or
    without maps; CropIncomplete when some could not be made."""
    from rasterio.errors import RasterioError

    outline = flight_outline(survey)
    if outline is None:
        log.info("crop: survey %s has no outline to cut along", survey.id)
        return []
    maps = {kind: full_maps(db, survey, SOURCES[kind]) for kind in SOURCES}
    folders = {kind: folder(survey, kind) for kind in SOURCES}
    boundary = json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature",
        "properties": {"field": survey.field.name, "flight": survey.name, "area_hectares": outline.area_hectares,
                       "made_from": "flight plan" if outline.from_flight_plan else "photo positions and ground targets"},
        "geometry": outline.geometry,
    }]}, indent=2)
    total = sum(p.stat().st_size for m in maps.values() for p in m.values())
    survey_id = survey.id
    db.commit()  # minutes of reading and writing files: no transaction stays open through it

    done = 0
    files: list[CroppedFile] = []
    failed: list[tuple[str, Exception]] = []
    for kind, layers in maps.items():
        if not layers:
            continue
        made = folders[kind].with_name(folders[kind].name + ".part")
        shutil.rmtree(made, ignore_errors=True)  # left by a run that was cut off
        made.mkdir(parents=True)
        try:
            for layer, path in layers.items():
                size, target = path.stat().st_size, made / _file_name(layer, kind)
                with progress.part(done / total, (done + size) / total, f"Cropping the {kind} map: {layer}"):
                    try:
                        if crop_raster(path, target, outline.geometry, rgb=layer == "RGB"):
                            files.append(CroppedFile(kind, layer, folders[kind] / target.name))
                        else:
                            log.warning("crop: %s has nothing inside the outline", path)
                    except (OSError, RasterioError) as exc:  # one bad file does not cost the others
                        log.error("crop: %s: %s", path, exc)
                        target.unlink(missing_ok=True)
                        failed.append((f"{layer} ({kind})", exc))
                done += size
            if any(made.iterdir()):
                (made / BOUNDARY_FILE).write_text(boundary)
                _put_in_place(made, folders[kind])
                with progress.part(done / total, done / total, f"Making small pictures of the cropped {kind} map"):
                    _renew_previews(survey_id, [f for f in files if f.kind == kind])
        finally:
            shutil.rmtree(made, ignore_errors=True)
    log.info("crop: survey %s: %d files", survey_id, len(files))
    if failed:
        raise CropIncomplete(
            f"These maps could not be cropped: {', '.join(name for name, _ in failed)}. "
            + ("The others were. " if files else "") + "The full maps were not changed.",
            "; ".join(f"{name}: {type(exc).__name__}: {exc}" for name, exc in failed))
    return files


def out_of_date(survey: models.Survey) -> bool:
    """The flight has cropped copies, cut along another line than its outline now."""
    outline = flight_outline(survey)
    if outline is None:
        return False
    now = json.loads(json.dumps(outline.geometry))
    for kind in SOURCES:
        path = folder(survey, kind) / BOUNDARY_FILE
        try:
            if json.loads(path.read_text())["features"][0]["geometry"] != now:
                return True
        except FileNotFoundError:
            continue
        except (OSError, ValueError, LookupError, TypeError):  # edited, or cut off half-way
            return True
    return False


def crop_after_map(db: Session, survey: models.Survey) -> None:
    """After a map was made or moved. The map itself is finished by then: a
    problem here (a full disk, say) must not make it count as failed."""
    if not settings.crop_maps:
        return
    try:
        crop_survey(db, survey)
    except Exception:
        db.rollback()
        log.exception("survey %s: the map is made, but not its cropped copies", survey.id)
