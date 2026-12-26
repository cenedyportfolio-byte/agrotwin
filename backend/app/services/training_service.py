"""Training OP (admins): square pictures cut from an orthophoto, for labelling
and for training a model such as the weed detector. The orthophoto is one of a
flight's maps, or a file added from somebody's disk (training_orthophotos).

    <the flight's maps>/Training/
        <orthophoto>_RGB/    the pictures as JPG, for labelling
        <orthophoto>_TIF/    the same pieces as TIFF, with their position
    in each:
        images/<orthophoto>_r003_c005.jpg
        tiles.csv     where each picture lies: pixels in the map, coordinates
        dataset.json  the settings, the map's coordinate system and pixel grid

<orthophoto> is the flight's name in files (results_service.label) or the added
file's name; for other maps than the detailed RGB one with the map in it, as in
<orthophoto>_Quick_RGB or <orthophoto>_NDVI_TIF.

- The full map is only read, one picture at a time, so a map of any size fits
  in memory. A flight's map can be cut inside the field outline: the same line
  as the cropped copies (crop_service).
- The pictures cover everything. Where the last one of a row or column would
  stick out, it is moved back inside ("shift": only real pixels, it overlaps
  its neighbour), or filled up with a mirror image of its own pixels
  ("mirror"). None is dropped for lying at an edge.
- Emptiness is measured on the map's own transparency, mask or "no data" value
  and the outline, not on dark colours: shadows and dark soil are not "empty".
  Only a file with none of these is judged by colour: a plain black or a plain
  white area counts as background.
- A folder is never written over: labels are often saved next to the pictures.
  Cutting again makes ..._RGB_2 and ..._TIF_2. Folders with the same number hold
  the same pieces under the same names, so a label made on a JPG fits the TIFF.
  Deleting a set leaves files it didn't make.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import os
import shutil
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
from sqlalchemy.orm import Session

from app import models
from app.services import crop_service, progress, results_service
from app.services.survey_service import flight_outline

log = logging.getLogger(__name__)

# the maps by SurveyAsset.source; "imported": made in another program and added on the flight's page
SOURCES = {**crop_service.SOURCES, "imported": ("manual_import",)}
WORD = {**crop_service.WORD, "imported": "Imported"}
FOLDER = "Training"
ENDING = {"jpg": "RGB", "png": "PNG", "tif": "TIF"}  # of a set's folder, by the type of its files
IMAGES, TABLE, INFO = "images", "tiles.csv", "dataset.json"
MAX_TILES = 50_000  # a ZIP lists at most 65,535 files
MIN_FREE_BYTES = 2 * 1024**3  # the disk also holds the database
SMALL_PX = 2048  # the long side of the map's reduced mask that `estimate` counts on
THUMB_PX = 320
SAMPLES = 8  # pictures of each set shown on the page
PLAIN = 3  # how far from pure black or white (0-255) still counts as background


class TrainingProblem(ValueError):
    """What was asked for can't be made; the message says why."""


@dataclass(frozen=True)
class Options:
    kind: str = "detailed"  # detailed | quick | imported (SOURCES) | added (training_orthophotos)
    layer: str = "RGB"  # crop_service.LAYERS; "" for an added orthophoto
    area: str = "field"  # field: inside the outline | full: the whole map
    tile_px: int = 1024
    overlap_percent: int = 0
    format: str = "both"  # jpg | png | tif | both: a folder with JPG and one with TIFF
    quality: int = 95  # of a JPG
    edges: str = "shift"  # shift | mirror
    max_empty_percent: int = 70  # a picture with more of it empty is left out


@dataclass(frozen=True)
class Tile:
    row: int
    col: int
    x: int  # its top left corner, in the map's pixels
    y: int
    width: int  # the part of it that lies on the map; smaller than the picture when that is filled up
    height: int


@dataclass(frozen=True)
class Source:
    """What pictures are cut from."""

    label: str  # in the names of the pictures and of the ZIP
    root: Path  # the folder of its sets
    maps: dict[tuple[str, str], Path]  # (kind, layer) -> GeoTIFF
    about: dict  # what dataset.json says of it
    outline: Callable[[], dict | None] = lambda: None  # GeoJSON, longitude/latitude


# ---------------------------------------------------------------------------
# the map
# ---------------------------------------------------------------------------


def flight(db: Session, survey: models.Survey) -> Source:
    def outline() -> dict | None:
        found = flight_outline(survey)
        return found.geometry if found else None

    return Source(
        label=results_service.label(survey),
        root=results_service.outputs_dir(survey) / FOLDER,
        maps={(kind, layer): path for kind, sources in SOURCES.items()
              for layer, path in crop_service.full_maps(db, survey, sources).items()},
        about={"flight": survey.name, "field": survey.field.name if survey.field else None, "survey_id": survey.id},
        outline=outline,
    )


def maps(source: Source) -> list[dict]:
    """The maps that can be cut, a flight's detailed ones first."""
    import rasterio
    from rasterio.errors import RasterioError

    out = []
    for (kind, layer), path in source.maps.items():
        try:
            with rasterio.open(path) as src:
                out.append({"kind": kind, "layer": layer, "width": src.width, "height": src.height,
                            "gsd_cm": _gsd_cm(src), "picture": _is_picture(src)})
        except RasterioError as exc:
            log.warning("training: %s: %s", path, exc)
    return out


def _gsd_cm(src) -> float | None:
    if src.crs is None or not src.crs.is_projected:
        return None
    t = src.transform
    return math.sqrt(abs(t.a * t.e - t.b * t.d)) * src.crs.linear_units_factor[1] * 100


def _is_picture(src) -> bool:
    """Colours (or greys) as they are seen: can be saved as JPG or PNG. A band or an index holds measurements."""
    return src.dtypes[0] == "uint8"


def check(source: Source, options: Options) -> tuple[Path, dict | None]:
    """The map to cut and the line to stay inside; TrainingProblem if there is none."""
    import rasterio
    from rasterio.errors import RasterioError

    path = source.maps.get((options.kind, options.layer))
    if path is None:
        raise TrainingProblem("There is no such map here.")
    if options.format != "tif":
        try:
            with rasterio.open(path) as src:
                picture = _is_picture(src)
        except RasterioError as exc:
            raise TrainingProblem("The map's file can't be read.") from exc
        if not picture:
            raise TrainingProblem("This map holds measured values, not colours: choose TIFF.")
    if options.area == "full":
        return path, None
    outline = source.outline()
    if outline is None:
        raise TrainingProblem("There is no field outline to cut along. Choose the whole map instead.")
    return path, outline


def _starts(length: int, tile: int, step: int, edges: str) -> list[int]:
    """Where the pictures begin along one side: they reach its end."""
    if length <= tile:
        return [0]
    starts = list(range(0, length - tile + 1, step))
    if starts[-1] + tile < length:
        starts.append(length - tile if edges == "shift" else starts[-1] + step)
    return starts


def _grid(src, line, options: Options) -> list[Tile]:
    x0, y0, x1, y1 = 0, 0, src.width, src.height
    if line is not None:
        a, b, c, d = line.bounds
        x0, y0 = max(0, math.floor(a)), max(0, math.floor(b))
        x1, y1 = min(src.width, math.ceil(c)), min(src.height, math.ceil(d))
        if x1 <= x0 or y1 <= y0:
            return []
    size = options.tile_px
    step = size - round(size * options.overlap_percent / 100)
    columns, rows = _starts(x1 - x0, size, step, options.edges), _starts(y1 - y0, size, step, options.edges)
    if len(columns) * len(rows) > MAX_TILES:
        raise TrainingProblem(f"That makes {len(columns) * len(rows):,} pictures; {MAX_TILES:,} is the most. "
                              "Choose a larger size or less overlap.")
    return [Tile(r, c, x0 + x, y0 + y, min(size, x1 - x0 - x), min(size, y1 - y0 - y))
            for r, y in enumerate(rows) for c, x in enumerate(columns)]


# ---------------------------------------------------------------------------
# which pixels are there
# ---------------------------------------------------------------------------


def _alpha_band(src) -> int | None:
    from rasterio.enums import ColorInterp

    return src.colorinterp.index(ColorInterp.alpha) + 1 if ColorInterp.alpha in src.colorinterp else None


def _seen(src, data: np.ndarray, window=None) -> tuple[np.ndarray, bool]:
    """Where the map shows something, and whether the file itself says so.
    `data`: all its bands, in `window`."""
    from rasterio.enums import MaskFlags

    alpha = _alpha_band(src)
    if alpha:
        return data[alpha - 1] > 0, True
    if MaskFlags.per_dataset in src.mask_flag_enums[0]:  # a mask inside the file, usual with JPEG compression
        return src.read_masks(1, window=window, out_shape=data.shape[1:]) > 0, True
    real = np.isfinite(data) if data.dtype.kind == "f" else np.ones(data.shape, bool)
    if src.nodata is not None:
        return (real if np.isnan(src.nodata) else real & (data != src.nodata)).any(axis=0), True
    # nothing says what is empty: a plain black or plain white background (about: JPEG blurs it a little)
    colour = data[:3]
    if data.dtype == np.uint8:
        return ~((colour <= PLAIN).all(axis=0) | (colour >= 255 - PLAIN).all(axis=0)), False
    return real.all(axis=0) & (colour != 0).any(axis=0), False


def _empty_value(src) -> float:
    return 0 if _alpha_band(src) or src.nodata is None else src.nodata


def _too_empty(filled: float, options: Options) -> bool:
    """`filled`: the share of the picture with real map in it (a mirrored part is not)."""
    return filled <= 0 or (1 - filled) * 100 > options.max_empty_percent


_mask_lock = threading.Lock()  # the page asks again with each change: one reads the map, the others wait for it


@lru_cache(maxsize=8)
def _small_mask(path: str, _mtime: int) -> np.ndarray:
    import rasterio
    from rasterio.enums import Resampling

    with rasterio.open(path, num_threads="ALL_CPUS") as src:
        shrink = min(1.0, SMALL_PX / max(src.width, src.height))
        size = max(1, round(src.height * shrink)), max(1, round(src.width * shrink))
        alpha = _alpha_band(src)
        if alpha:
            return src.read(alpha, out_shape=size, resampling=Resampling.nearest) > 0
        return _seen(src, src.read(out_shape=(src.count, *size), resampling=Resampling.nearest))[0]


def estimate(source: Source, path: Path, outline: dict | None, options: Options) -> dict:
    """How many pictures these settings make, counted on a reduced copy of the
    map, and the names of the folders they would be put in."""
    import rasterio
    from rasterio.features import geometry_mask

    with rasterio.open(path) as src:
        line = crop_service.pixel_outline(src, outline) if outline else None
        tiles = _grid(src, line, options)
        width, height = src.width, src.height
    _, folders = _names(source, options, _fingerprint(path, line, options))
    with _mask_lock:
        mask = _small_mask(str(path), path.stat().st_mtime_ns)
    fx, fy = mask.shape[1] / width, mask.shape[0] / height
    if line is not None:
        mask = mask & geometry_mask([line], mask.shape, rasterio.Affine.scale(1 / fx, 1 / fy), invert=True)
    total = np.pad(mask.astype(np.int64), ((1, 0), (1, 0))).cumsum(0).cumsum(1)  # any rectangle's sum in four reads
    kept = 0
    for t in tiles:
        a, b = int(t.x * fx), int(t.y * fy)
        c, d = max(a + 1, round((t.x + t.width) * fx)), max(b + 1, round((t.y + t.height) * fy))
        c, d = min(c, mask.shape[1]), min(d, mask.shape[0])
        share = (total[d, c] - total[b, c] - total[d, a] + total[b, a]) / ((c - a) * (d - b))
        kept += not _too_empty(share * t.width * t.height / options.tile_px**2, options)
    return {"rows": max((t.row for t in tiles), default=-1) + 1, "columns": max((t.col for t in tiles), default=-1) + 1,
            "images": kept, "left_out": len(tiles) - kept, "folders": list(folders.values())}


# ---------------------------------------------------------------------------
# making a set
# ---------------------------------------------------------------------------


def _read(src, line, tile: Tile, options: Options) -> tuple[np.ndarray, float]:
    """The picture (all the map's bands, empty where there is nothing) and how much of it is real map."""
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.windows import Window

    window = Window(tile.x, tile.y, tile.width, tile.height)
    data = src.read(window=window)
    seen, sure = _seen(src, data, window)
    if sure:  # a white target in a file without transparency stays white
        data[:, ~seen] = _empty_value(src)
    if line is not None:
        inside = geometry_mask([line], seen.shape, rasterio.Affine.translation(tile.x, tile.y), invert=True)
        data[:, ~inside] = _empty_value(src)
        seen = seen & inside
    size = options.tile_px
    if data.shape[1:] != (size, size):
        pad = ((0, 0), (0, size - tile.height), (0, size - tile.width))
        data = np.pad(data, pad, mode="reflect") if options.edges == "mirror" \
            else np.pad(data, pad, constant_values=_empty_value(src))
    return data, float(seen.sum()) / size**2


def _save(src, data: np.ndarray, tile: Tile, path: Path, options: Options) -> None:
    import rasterio
    from PIL import Image
    from rasterio.enums import ColorInterp

    if options.format != "tif":
        # RGB in both formats: many training programs do not take a fourth, transparent band
        picture = Image.fromarray(np.moveaxis(data[:3], 0, -1).copy() if len(data) >= 3 else data[0])
        if options.format == "png":
            picture.save(path, "PNG")
        else:
            picture.save(path, "JPEG", quality=options.quality, subsampling=0)  # leaves' edges keep their colour
        return
    is_float = data.dtype.kind == "f"
    profile = dict(
        driver="GTiff", width=options.tile_px, height=options.tile_px, count=src.count, dtype=data.dtype, crs=src.crs,
        # from the map's top left corner, also on a map turned onto surveyed points
        transform=src.transform * rasterio.Affine.translation(tile.x, tile.y), nodata=src.nodata,
        compress="deflate", predictor=3 if is_float else 2, interleave="pixel" if src.count > 1 else "band",
    )
    if src.colorinterp[0] == ColorInterp.red:
        profile["photometric"] = "RGB"
    with rasterio.open(path, "w", **profile) as dst:
        dst.colorinterp = src.colorinterp
        dst.scales, dst.offsets = src.scales, src.offsets
        for i, text in enumerate(src.descriptions, 1):
            if text:
                dst.set_band_description(i, text)
        dst.write(data)


def _fingerprint(path: Path, line, options: Options) -> str:
    """The same for two sets that hold the same pieces of the same map."""
    file = path.stat()
    what = [path.name, file.st_size, int(file.st_mtime), line.wkb_hex if line is not None else None,
            options.tile_px, options.overlap_percent, options.edges, options.max_empty_percent]
    return hashlib.sha256(json.dumps(what).encode()).hexdigest()[:16]


def _pieces_in(folder: Path) -> str | None:
    """_fingerprint of the set in this folder; None when it is no set of ours (any more)."""
    try:
        return json.loads((folder / INFO).read_text(encoding="utf-8"))["pieces"]
    except (OSError, ValueError, LookupError, TypeError):
        return None


def _names(source: Source, options: Options, pieces: str) -> tuple[str, dict[str, str]]:
    """What the pictures' names begin with, and the new folder of each file
    type. They get the first number where none of these folders exists and the
    folders of the other file types, if any, hold the same `pieces`."""
    base = "_".join([source.label, *([WORD[options.kind]] if options.kind in ("quick", "imported") else ()),
                     *([options.layer] if options.layer not in ("", "RGB") else ())])
    wanted = ("jpg", "tif") if options.format == "both" else (options.format,)
    n = 1
    while True:
        number = f"_{n}" if n > 1 else ""
        folders = {form: f"{base}_{ending}{number}" for form, ending in ENDING.items()}
        if not any((source.root / name).exists() and (form in wanted or _pieces_in(source.root / name) != pieces)
                   for form, name in folders.items()):
            return base + number, {form: folders[form] for form in wanted}
        n += 1


def run(source: Source, options: Options) -> None:
    """make() for a job: what goes wrong is told as the job's error."""
    from rasterio.errors import RasterioError

    from app.services.processing_service import FlightProblem

    try:
        make(source, options)
    except TrainingProblem as exc:
        raise FlightProblem(str(exc)) from exc
    except (OSError, RasterioError) as exc:
        raise FlightProblem("The training images could not be made: a file could not be read or written. "
                            "The orthophoto was not changed.", f"{type(exc).__name__}: {exc}") from exc


def make(source: Source, options: Options) -> list[str]:
    """Cuts the pictures, in one folder for each file type, and returns the
    folders' names. A folder shows up only when it is complete."""
    import rasterio
    from rasterio.warp import transform as to_lonlat

    path, outline = check(source, options)
    here = source.root
    here.mkdir(parents=True, exist_ok=True)
    for old in here.glob("*.part"):  # left by a run that was cut off; a source has one job at a time
        shutil.rmtree(old, ignore_errors=True)
    parts: dict[str, Path] = {}
    try:
        with rasterio.open(path) as src:
            line = crop_service.pixel_outline(src, outline) if outline else None
            tiles = _grid(src, line, options)
            pieces = _fingerprint(path, line, options)
            begin, names = _names(source, options, pieces)
            each = {form: replace(options, format=form) for form in names}
            for form, name in names.items():
                parts[form] = here / f"{name}.part"
                (parts[form] / IMAGES).mkdir(parents=True)
            rows, size, left_out = [], dict.fromkeys(names, 0), 0
            for i, tile in enumerate(tiles, 1):
                if i % 50 == 1 and shutil.disk_usage(here).free < MIN_FREE_BYTES:
                    raise TrainingProblem("Stopped: the disk with AgroTwin's data is almost full.")
                data, filled = _read(src, line, tile, options)
                if _too_empty(filled, options):
                    left_out += 1
                else:
                    picture = f"{begin}_r{tile.row + 1:03d}_c{tile.col + 1:03d}"
                    for form, part in parts.items():
                        file = part / IMAGES / f"{picture}.{form}"
                        _save(src, data, tile, file, each[form])
                        size[form] += file.stat().st_size
                    x, y = src.transform * (tile.x + options.tile_px / 2, tile.y + options.tile_px / 2)
                    rows.append([picture, tile.row + 1, tile.col + 1, tile.x, tile.y, options.tile_px, options.tile_px,
                                 round(filled * 100, 1), x, y])
                progress.report(i, len(tiles), "pieces of the map")
            if not rows:
                raise TrainingProblem("No picture is full enough. Allow more empty area, or choose a smaller size.")
            # a picture without coordinates can be cut too: its table then only has the pixels
            lon, lat = to_lonlat(src.crs, "EPSG:4326", [r[-2] for r in rows], [r[-1] for r in rows]) if src.crs \
                else ([], [])
            info = {
                **source.about, "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "map": path.name, "images": len(rows), "left_out": left_out,
                "gsd_cm": _gsd_cm(src), "crs": src.crs.to_string() if src.crs else None,
                # map coordinates = transform * (x, y in the map's pixels): places a label on the field
                "transform": list(src.transform)[:6], "pieces": pieces,
            }
        for form, part in parts.items():
            with (part / TABLE).open("w", newline="", encoding="utf-8") as fh:
                table = csv.writer(fh)
                table.writerow(["file", "row", "column", "x", "y", "width", "height", "filled_percent",
                                "centre_map_x", "centre_map_y", "centre_longitude", "centre_latitude"])
                table.writerows([f"{r[0]}.{form}", *r[1:-2],
                                 *((round(r[-2], 3), round(r[-1], 3), round(lon[i], 8), round(lat[i], 8))
                                   if lon else ("",) * 4)] for i, r in enumerate(rows))
            (part / INFO).write_text(json.dumps({"name": names[form], **info, "size_bytes": size[form],
                                                 "options": asdict(each[form])}, indent=2, ensure_ascii=False), encoding="utf-8")
        for form, part in parts.items():
            os.replace(part, here / names[form])
    finally:
        for part in parts.values():
            shutil.rmtree(part, ignore_errors=True)
    log.info("training: %s: %d pictures, %d left out", ", ".join(names.values()), len(rows), left_out)
    return list(names.values())


# ---------------------------------------------------------------------------
# the sets on disk
# ---------------------------------------------------------------------------


def _files(folder: Path) -> list[str]:
    with (folder / TABLE).open(newline="", encoding="utf-8") as fh:
        return [row["file"] for row in csv.DictReader(fh)]


def sets(root: Path) -> list[dict]:
    """The sets in this folder, the newest first; those made together by name."""
    out = []
    for path in root.glob(f"*/{INFO}") if root.is_dir() else ():
        if path.parent.suffix == ".part":
            continue
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
            files = _files(path.parent)
            every = max(1, len(files) / SAMPLES)
            out.append({**{k: info[k] for k in ("made_at", "images", "left_out", "size_bytes", "gsd_cm", "options")},
                        "name": path.parent.name, "folder": str(path.parent),
                        "samples": [files[int(i * every)] for i in range(min(SAMPLES, len(files)))]})
        except (OSError, ValueError, KeyError, TypeError) as exc:  # edited by hand, or not one of ours
            log.warning("training: %s cannot be read: %s", path, exc)
    return sorted(sorted(out, key=lambda s: s["name"]), key=lambda s: s["made_at"], reverse=True)


def find(root: Path, name: str) -> Path | None:
    """The folder of one of the sets; a name is never used as a path."""
    return next((p.parent for p in root.glob(f"*/{INFO}") if p.parent.name == name and p.parent.suffix != ".part"), None) \
        if root.is_dir() else None


def image(folder: Path, file: str) -> Path | None:
    return folder / IMAGES / file if file in _files(folder) and (folder / IMAGES / file).is_file() else None


def thumbnail(folder: Path, path: Path) -> bytes:
    """A small picture (WebP) of one of the set's, in the colours its layer has in the app."""
    from PIL import Image

    if path.suffix != ".tif":
        picture = Image.open(path)
        picture.draft(None, (THUMB_PX * 2, THUMB_PX * 2))
        picture.thumbnail((THUMB_PX, THUMB_PX))
    else:
        import rasterio

        from app.services.orthomosaic_service import to_display

        with rasterio.open(path) as src:
            data, dtype = src.read(), src.dtypes[0]
            seen, _ = _seen(src, data)
        step = max(1, data.shape[1] // THUMB_PX)
        data, seen = data[:3 if len(data) >= 3 else 1, ::step, ::step], seen[::step, ::step]
        layer = json.loads((folder / INFO).read_text(encoding="utf-8"))["options"]["layer"]
        kind = next((t for t, name in crop_service.LAYERS.items() if name == layer), "orthomosaic")
        picture = Image.fromarray(to_display(np.where(seen, data, 0).astype(np.float32), seen,
                                             "dsm" if kind == "dtm" else kind, dtype))
    out = io.BytesIO()
    picture.save(out, "WEBP", quality=80)
    return out.getvalue()


def archive_files(folder: Path) -> list[tuple[str, Path]]:
    """What a ZIP of the set holds: its folder, as it is on the disk."""
    return [(f"{folder.name}/{name}", folder / name) for name in (INFO, TABLE)] + [
        (f"{folder.name}/{IMAGES}/{f}", path) for f in _files(folder) if (path := folder / IMAGES / f).is_file()]


def delete(folder: Path) -> int:
    """Deletes the files the set was made with, and the folder if it is empty
    then. Returns how many other files (labels, say) were left in it."""
    for file in _files(folder):
        (folder / IMAGES / file).unlink(missing_ok=True)
    for name in (TABLE, INFO):
        (folder / name).unlink(missing_ok=True)
    for path in (folder / IMAGES, folder):
        try:
            path.rmdir()
        except OSError:  # something is still in it
            pass
    return sum(1 for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else 0
