"""Training OP (admins): square pictures cut from an orthophoto, for labelling
and for training a model such as the weed detector. The orthophoto is one of a
flight's maps, or a file added from somebody's disk (training_orthophotos).

    <the flight's maps>/Training/
        <orthophoto>_RGB/    the pictures as JPG, for labelling
        <orthophoto>_TIF/    the same pieces as TIFF, with their position
        <orthophoto>_NIR/, <orthophoto>_NIR_TIF/, <orthophoto>_NDVI/, ...
                             the same squares of the bands and vegetation indices
    in each:
        images/<orthophoto>_r003_c005.jpg
        tiles.csv     where each picture lies: pixels in the map, coordinates
        dataset.json  the settings, the map's coordinate system and pixel grid

<orthophoto> is the flight's name in files (results_service.label) or the added
file's name; for the quick and imported maps with that word behind it, as in
<orthophoto>_Quick_RGB.

- The RGB map, the bands and the vegetation indices are cut on the same squares:
  those of the RGB map, whose pixels the coarser maps are enlarged to
  (band_tiles). What is cut together gets the same pictures under the same
  names, so an annotation made on one fits all: a square that is too empty in
  one map is left out of all. A map cut later gets the pictures that are there.
- The full map is only read, one picture at a time, so a map of any size fits
  in memory.
- It can be cut inside the field line. A flight's is the line of its cropped
  copies (crop_service), a file's that of the AgroTwin field on the same ground;
  another one can be drawn, or read from a file, for either (training_line).
- The pictures cover everything. Where the last one of a row or column would
  stick out, it is moved back inside ("shift": only real pixels, it overlaps
  its neighbour), or filled up with a mirror image of its own pixels
  ("mirror"). None is dropped for lying at an edge.
- Emptiness is measured on the map's own transparency, mask or "no data" value
  and the outline, not on dark colours: shadows and dark soil are not "empty".
  Only a file with none of these is judged by colour: a plain black or a plain
  white area counts as background.
- Measurements (bands, indices, heights) keep their values in a TIFF. As JPG or
  PNG they are grey pictures, stretched once for the whole map.
- A folder is never written over: labels are often saved next to the pictures.
  Cutting again makes ..._RGB_2 and ..._TIF_2. Folders with the same number hold
  the same pieces under the same names, so a label made on a JPG fits the TIFF.
  Deleting a set leaves files it didn't make.

What is made from the sets later lies next to them: larger pictures
(training_enhance: <set>_LocalSR_x2/) and the labels (training_labels:
<orthophoto>_Labels/, for all the sets with the same number).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
from shapely.errors import ShapelyError
from shapely.geometry import shape
from sqlalchemy.orm import Session

from app import models
from app.services import band_tiles, crop_service, progress, results_service
from app.services.storage_service import move
from app.services.survey_service import flight_outline

log = logging.getLogger(__name__)

# the maps by SurveyAsset.source; "imported": made in another program and added on the flight's page
SOURCES = {**crop_service.SOURCES, "imported": ("manual_import",)}
WORD = {**crop_service.WORD, "imported": "Imported"}
FOLDER = "Training"
RGB = ("RGB", "")  # the layers that give the pixel grid: a flight's RGB map, an added orthophoto
ALONE = ("FALSE_COLOR", "DSM", "DTM")  # a flight's layers that are cut in their own pixels
FORMATS = ("jpg", "png", "tif")
IMAGES, TABLE, INFO = "images", "tiles.csv", "dataset.json"
STITCHED = "stitched.tif"  # in a set made by training_enhance: its pictures, put together again
UNFINISHED = (".part", ".making")  # the end of a folder's name while it is filled: here, by training_enhance
LABELS, LABELS_INFO = "Labels", "project.json"  # training_labels: <group>_Labels/, and what it is for
LINE = "boundary.geojson"  # next to the sets: the line chosen for this orthophoto
MAX_TILES = 50_000
MIN_FREE_BYTES = 2 * 1024**3  # the disk also holds the database
SMALL_PX = 2048  # the long side of the map's reduced mask that `estimate` counts on
THUMB_PX = 320
SAMPLES = 8  # pictures of each set shown on the page
PLAIN = 3  # how far from pure black or white (0-255) still counts as background
STRETCH = (0.5, 99.5)  # the percentiles of a map's measurements that are black and white in a picture
MEASURED = 200  # on how many squares at most a map's position on the RGB map is measured
FEWEST = 5  # squares it takes to say how far it is off


class TrainingProblem(ValueError):
    """What was asked for can't be made; the message says why."""


@dataclass(frozen=True)
class Options:
    kind: str = "detailed"  # detailed | quick | imported (SOURCES) | added (training_orthophotos)
    layer: str = "RGB"  # crop_service.LAYERS; "" for an added orthophoto
    also: tuple[str, ...] = ()  # the layers cut with it, on the same squares
    area: str = "field"  # field: inside the outline | full: the whole map
    tile_px: int = 1024
    overlap_percent: int = 0
    format: str = "both"  # jpg | png | tif | both: a folder with JPG and one with TIFF, for each layer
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
class Line:
    """A field line: what lies outside is not cut."""

    geometry: dict  # GeoJSON, longitude/latitude
    made_from: str  # photos | flight_plan | field (one in AgroTwin) | drawn | file
    name: str | None = None  # of that field or file
    chosen: bool = False  # kept in the file LINE: no other line takes its place by itself


@dataclass(frozen=True)
class Source:
    """What pictures are cut from."""

    label: str  # in the names of the pictures and of the ZIP
    root: Path  # the folder of its sets
    maps: dict[tuple[str, str], Path]  # (kind, layer) -> GeoTIFF
    about: dict  # what dataset.json says of it
    automatic: Callable[[], Line | None] = lambda: None  # its field line when none was chosen
    crop: str | None = None  # what grows there, where it is known

    def line(self) -> Line | None:
        return self._chosen() or self.automatic()

    def _chosen(self) -> Line | None:
        path = self.root / LINE
        try:
            feature = json.loads(path.read_text(encoding="utf-8"))["features"][0]
            said = feature.get("properties") or {}
            return Line(feature["geometry"], said.get("made_from", "file"), said.get("name"), chosen=True) \
                if shape(feature["geometry"]).area > 0 else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError, LookupError, TypeError, AttributeError, ShapelyError) as exc:  # edited by hand
            log.warning("training: %s cannot be read: %s", path, exc)
            return None


# ---------------------------------------------------------------------------
# the map
# ---------------------------------------------------------------------------


def flight(db: Session, survey: models.Survey) -> Source:
    def outline() -> Line | None:
        found = flight_outline(survey)
        return Line(found.geometry, "flight_plan" if found.from_flight_plan else "photos") if found else None

    return Source(
        label=results_service.label(survey),
        root=results_service.outputs_dir(survey) / FOLDER,
        maps={(kind, layer): path for kind, sources in SOURCES.items()
              for layer, path in crop_service.full_maps(db, survey, sources).items()},
        about={"flight": survey.name, "field": survey.field.name if survey.field else None, "survey_id": survey.id},
        automatic=outline,
        crop=survey.field.crop_type if survey.field and survey.field.crop_type != "other" else None,
    )


def maps(source: Source) -> list[dict]:
    """The maps that can be cut, a flight's detailed ones first. `grid`: the
    layer in whose pixels a map is cut; maps with the same one show the same squares."""
    import rasterio
    from rasterio.errors import RasterioError

    out = []
    for (kind, layer), path in source.maps.items():
        try:
            with rasterio.open(path) as src:
                out.append({"kind": kind, "layer": layer, "width": src.width, "height": src.height,
                            "gsd_cm": _gsd_cm(src), "picture": _is_picture(src), "grid": _grid_layer(source, kind, layer)})
        except RasterioError as exc:
            log.warning("training: %s: %s", path, exc)
    return out


def _grid_layer(source: Source, kind: str, layer: str) -> str:
    """The layer in whose pixels this one is cut: the RGB map's. Its own when
    there is none, or when a file has no coordinates to lay one on the other."""
    import rasterio
    from rasterio.errors import RasterioError

    def placed(name: str) -> bool:
        try:
            with rasterio.open(source.maps[kind, name]) as src:
                return src.crs is not None
        except RasterioError:
            return False

    rgb = next((name for name in RGB if (kind, name) in source.maps), layer)
    return rgb if rgb != layer and layer not in ALONE and placed(rgb) and placed(layer) else layer


def _gsd_cm(src) -> float | None:
    if src.crs is None or not src.crs.is_projected:
        return None
    t = src.transform
    return math.sqrt(abs(t.a * t.e - t.b * t.d)) * src.crs.linear_units_factor[1] * 100


def _is_picture(src) -> bool:
    """Colours (or greys) as they are seen. A band or an index holds measurements."""
    return src.dtypes[0] == "uint8"


def check(source: Source, options: Options) -> tuple[dict[str, Path], dict | None]:
    """The maps to read by layer, the one whose pixels are used first, and the
    line to stay inside; TrainingProblem if there is none."""
    import rasterio
    from rasterio.errors import RasterioError

    chosen = dict.fromkeys((options.layer, *options.also))
    if any((options.kind, layer) not in source.maps for layer in chosen):
        raise TrainingProblem("There is no such map here.")
    grids = {_grid_layer(source, options.kind, layer) for layer in chosen}
    if len(grids) > 1:
        raise TrainingProblem("These maps can't be cut on the same squares. Cut them one at a time.")
    found = {layer: source.maps[options.kind, layer] for layer in dict.fromkeys((*grids, *chosen))}
    try:
        for path in found.values():
            rasterio.open(path).close()
    except RasterioError as exc:
        raise TrainingProblem("The map's file can't be read.") from exc
    if options.area == "full":
        return found, None
    line = source.line()
    if line is None:
        raise TrainingProblem("There is no field line to cut along. Draw it first, or choose the whole map.")
    return found, line.geometry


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


def where_seen(src, data: np.ndarray, window=None) -> tuple[np.ndarray, bool]:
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


def _colours(src) -> int:
    """How many of the map's bands (the first ones) a picture shows: 3 of a colour map, else 1."""
    return 3 if src.count - (_alpha_band(src) is not None) >= 3 else 1


def _empty_value(src) -> float:
    return 0 if _alpha_band(src) or src.nodata is None else src.nodata


def _too_empty(filled: float, options: Options) -> bool:
    """`filled`: the share of the picture with real map in it (a mirrored part is not)."""
    return filled <= 0 or (1 - filled) * 100 > options.max_empty_percent


_overview_lock = threading.Lock()  # the page asks again with each change: one reads the maps, the others wait for it


@lru_cache(maxsize=16)
def _overview(path: str, _mtime: int, grid: band_tiles.Grid | None) -> tuple[np.ndarray, tuple[float, float]]:
    """A reduced copy of a map (on `grid`; None: on its own): where it shows
    something, and the values that are black and white in a picture of it."""
    import rasterio
    from rasterio.enums import Resampling

    if grid is not None:
        with band_tiles.on_grid(path, grid, rough=True) as src:
            data = src.read()
            seen, colours = where_seen(src, data)[0], _colours(src)
    else:
        with rasterio.open(path, num_threads="ALL_CPUS") as src:
            small, alpha, colours = small_grid(src), _alpha_band(src), _colours(src)
            if alpha and _is_picture(src):  # its transparency is all there is to know
                return src.read(alpha, out_shape=(small.height, small.width), resampling=Resampling.nearest) > 0, (0, 255)
            data = src.read(out_shape=(src.count, small.height, small.width), resampling=Resampling.nearest)
            seen = where_seen(src, data)[0]
    values = data[:colours, seen].astype(np.float64)
    values = values[np.isfinite(values)]
    black, white = np.percentile(values, STRETCH) if values.size else (0, 0)
    return seen, (float(black), float(white) if white > black else float(black) + 1)


def overview(path: Path) -> np.ndarray:
    """Where the map shows something, on its small_grid."""
    return _overviews({"": path})[""][0]


def small_grid(src) -> band_tiles.Grid:
    """The pixels of a map's reduced copy."""
    shrink = min(1.0, SMALL_PX / max(src.width, src.height))
    width, height = max(1, round(src.width * shrink)), max(1, round(src.height * shrink))
    return band_tiles.Grid(src.crs, src.transform * src.transform.scale(src.width / width, src.height / height), width, height)


def _overviews(found: dict[str, Path]) -> dict[str, tuple[np.ndarray, tuple[float, float]]]:
    """The _overview of each map, all on the first one's grid."""
    import rasterio

    first, *_ = found
    with rasterio.open(found[first]) as src:
        grid = small_grid(src)
    with _overview_lock, ThreadPoolExecutor(len(found)) as pool:
        views = pool.map(lambda path: _overview(str(path), path.stat().st_mtime_ns, None if path == found[first] else grid),
                         found.values())
        return dict(zip(found, views))


def estimate(source: Source, found: dict[str, Path], outline: dict | None, options: Options) -> dict:
    """How many pictures these settings make of each map, counted on reduced
    copies, and the names of the folders they would be put in. `already`: the
    sets that hold them of one of these maps. `found`: from check()."""
    import rasterio
    from rasterio.features import geometry_mask

    first, *_ = found
    with rasterio.open(found[first]) as src:
        line = crop_service.pixel_outline(src, outline) if outline else None
        tiles = _grid(src, line, options)
        width, height, colour = src.width, src.height, _colours(src) == 3
    pieces = _fingerprint(found[first], line, options)
    _, names, joined = _names(source, options, first, colour, pieces)
    already = [folder.name for folder in folders(source.root) if (info := _info(folder)).get("pieces") == pieces
               and not info.get("enhanced") and info["options"]["layer"] in (options.layer, *options.also)]
    if joined:
        kept = len(_squares(joined))
    else:
        mask = np.logical_and.reduce([seen for seen, _ in _overviews(found).values()])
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
    return {**_rows_columns(tiles), "images": kept, "left_out": len(tiles) - kept, "folders": list(names.values()),
            "joins": joined.name if joined else None, "already": already}


def _rows_columns(tiles: list[Tile]) -> dict[str, int]:
    return {"rows": max((t.row for t in tiles), default=-1) + 1, "columns": max((t.col for t in tiles), default=-1) + 1}


# ---------------------------------------------------------------------------
# making a set
# ---------------------------------------------------------------------------


@contextmanager
def _opened(found: dict[str, Path]) -> Iterator[dict]:
    """The maps, open: the first as it is, the others on its pixel grid."""
    import rasterio

    with ExitStack() as stack:
        first, *others = found
        layers = {first: stack.enter_context(rasterio.open(found[first]))}
        for layer in others:
            layers[layer] = stack.enter_context(band_tiles.on_grid(found[layer], layers[first]))
        yield layers


def _inside(line, tile: Tile) -> np.ndarray | None:
    """Which of the tile's pixels lie inside the outline; None without one."""
    import rasterio
    from rasterio.features import geometry_mask

    if line is None:
        return None
    return geometry_mask([line], (tile.height, tile.width), rasterio.Affine.translation(tile.x, tile.y), invert=True)


def _read(src, tile: Tile, inside: np.ndarray | None, options: Options) -> tuple[np.ndarray, np.ndarray]:
    """The picture (all the map's bands, empty where there is nothing), and
    where in the tile it shows something."""
    from rasterio.windows import Window

    window = Window(tile.x, tile.y, tile.width, tile.height)
    data = src.read(window=window)
    seen, sure = where_seen(src, data, window)
    if sure:  # a white target in a file without transparency stays white
        data[:, ~seen] = _empty_value(src)
    if inside is not None:
        data[:, ~inside] = _empty_value(src)
        seen = seen & inside
    size = options.tile_px
    if data.shape[1:] != (size, size):
        pad = ((0, 0), (0, size - tile.height), (0, size - tile.width))
        data = np.pad(data, pad, mode="reflect") if options.edges == "mirror" \
            else np.pad(data, pad, constant_values=_empty_value(src))
    return data, seen


def _picture(src, data: np.ndarray, levels: tuple[float, float] | None) -> np.ndarray:
    """What a JPG or PNG shows, one or three bands of 0-255: colours as they
    are, measurements stretched between `levels`, black where there is nothing."""
    shown, alpha = data[:_colours(src)], _alpha_band(src)
    if _is_picture(src):
        return shown
    black, white = levels
    there = np.isfinite(shown) & (data[alpha - 1] > 0 if alpha else shown != _empty_value(src))
    bright = (np.where(there, shown, black).astype(np.float32) - black) / (white - black)
    return (np.clip(bright, 0, 1) * 255).round().astype(np.uint8)


def _save(src, data: np.ndarray, tile: Tile, path: Path, options: Options, levels: tuple[float, float] | None) -> None:
    import rasterio
    from PIL import Image
    from rasterio.enums import ColorInterp

    if options.format != "tif":
        # RGB in both formats: many training programs do not take a fourth, transparent band
        shown = _picture(src, data, levels)
        picture = Image.fromarray(np.moveaxis(shown, 0, -1).copy() if len(shown) == 3 else shown[0])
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
    """The same for two sets cut on the same squares: those of the map in `path`."""
    file = path.stat()
    what = [path.name, file.st_size, int(file.st_mtime), line.wkb_hex if line is not None else None,
            options.tile_px, options.overlap_percent, options.edges, options.max_empty_percent]
    return hashlib.sha256(json.dumps(what).encode()).hexdigest()[:16]


def _info(folder: Path) -> dict:
    """What dataset.json says of the set in this folder; {} when it is no set of ours (any more)."""
    try:
        info = json.loads((folder / INFO).read_text(encoding="utf-8")) if (folder / TABLE).is_file() else {}
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def _squares(folder: Path) -> set[tuple[int, int]]:
    """Row and column (from 1) of the pictures the set in this folder was made with."""
    with (folder / TABLE).open(newline="", encoding="utf-8") as fh:
        return {(int(row["row"]), int(row["column"])) for row in csv.DictReader(fh)}


def _folder(base: str, layer: str, form: str, colour: bool) -> str:
    """JPG: <base>_RGB, <base>_NIR; of an added orthophoto without `colour`
    <base>_JPG. The other types: <base>_TIF, <base>_NIR_TIF."""
    if form == "jpg":
        return f"{base}_{layer or ('RGB' if colour else 'JPG')}"
    return "_".join([base, *([layer] if layer not in RGB else ()), form.upper()])


def _names(source: Source, options: Options, grid: str, colour: bool,
           pieces: str) -> tuple[str, dict[tuple[str, str], str], Path | None]:
    """What the pictures' names begin with, the new folder of each layer and
    file type, and one of the folders that are there already with the same
    pictures (None: there is none). `grid`: the layer whose pixels are used;
    `colour`: it shows colours. The folders get the first number where none of
    the new ones exists, and all the others that exist, and the labels, belong to
    the same `pieces`."""
    base = "_".join([source.label, *([WORD[options.kind]] if options.kind in ("quick", "imported") else ())])
    forms = ("jpg", "tif") if options.format == "both" else (options.format,)
    wanted = [(layer, form) for layer in dict.fromkeys((options.layer, *options.also)) for form in forms]
    begin = base if grid in RGB else f"{base}_{grid}"
    layers = [layer for kind, layer in source.maps if kind == options.kind and layer not in ALONE] if grid in RGB else [grid]
    n = 1
    while True:
        number = f"_{n}" if n > 1 else ""
        names = {(layer, form): _folder(base, layer, form, colour) + number for layer in layers for form in FORMATS}
        there = {key: source.root / name for key, name in names.items() if (source.root / name).exists()}
        if there.keys().isdisjoint(wanted) and all(_info(path).get("pieces") == pieces for path in there.values()) \
                and labels_for(source.root, begin + number) in (None, pieces):
            return begin + number, {key: names[key] for key in wanted}, next(iter(there.values()), None)
        n += 1


def labels_for(root: Path, group: str) -> str | None:
    """Which pieces (_fingerprint) the labels of this group belong to; None
    without labels. They outlive the pictures: other ones must not get their name."""
    try:
        return json.loads((root / f"{group}_{LABELS}" / LABELS_INFO).read_text(encoding="utf-8"))["pieces"]
    except (OSError, ValueError, LookupError, TypeError):
        return None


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
    """Cuts the pictures, in one folder for each layer and file type, and
    returns the folders' names. A folder shows up only when it is complete."""
    found, outline = check(source, options)
    here = source.root
    here.mkdir(parents=True, exist_ok=True)
    for old in here.glob("*.part"):  # left by a run that was cut off; a source has one job at a time
        shutil.rmtree(old, ignore_errors=True)
    first, *_ = found
    parts: dict[tuple[str, str], Path] = {}
    try:
        with _opened(found) as layers, ThreadPoolExecutor(len(layers)) as pool:
            grid = layers[first]
            line = crop_service.pixel_outline(grid, outline) if outline else None
            tiles = _grid(grid, line, options)
            pieces = _fingerprint(found[first], line, options)
            begin, names, joined = _names(source, options, first, _colours(grid) == 3, pieces)
            given = _squares(joined) if joined else None
            for key, name in names.items():
                parts[key] = here / f"{name}.part"
                (parts[key] / IMAGES).mkdir(parents=True)
            each = {key: replace(options, layer=key[0], also=(), format=key[1]) for key in names}
            measured = {layer for layer, form in names if form != "tif" and not _is_picture(layers[layer])}
            overviews = _overviews(found) if measured else {}
            levels = {layer: overviews[layer][1] for layer in measured}
            off: dict[str, list[float]] = {layer: [] for layer, _ in names if layer != first}
            every = math.ceil(len(tiles) / MEASURED)
            rows, size = [], dict.fromkeys(names, 0)

            def save(layer: str, tile: Tile, name: str, data: np.ndarray) -> None:
                for form in (form for other, form in names if other == layer):
                    file = parts[layer, form] / IMAGES / f"{name}.{form}"
                    _save(layers[layer], data, tile, file, each[layer, form], levels.get(layer))
                    size[layer, form] += file.stat().st_size

            for i, tile in enumerate(tiles, 1):
                if shutil.disk_usage(here).free < MIN_FREE_BYTES:
                    raise TrainingProblem("Stopped: the disk with AgroTwin's data is almost full.")
                place = tile.row + 1, tile.col + 1
                pictures = None
                if given is None or place in given:
                    pictures, seen = _pictures(layers, pool, tile, line, options, always=given is not None)
                if pictures:
                    name = f"{begin}_r{place[0]:03d}_c{place[1]:03d}"
                    list(pool.map(lambda layer: save(layer, tile, name, pictures[layer]), dict.fromkeys(k for k, _ in names)))
                    if off and i % every == 0:
                        for layer, shift in _shifts(layers, pool, pictures, seen, options, list(off)):
                            off[layer].append(shift)
                    x, y = grid.transform * (tile.x + options.tile_px / 2, tile.y + options.tile_px / 2)
                    rows.append([name, *place, tile.x, tile.y, options.tile_px, options.tile_px,
                                 round(_filled(seen, options) * 100, 1), x, y])
                progress.report(i, len(tiles), "pieces of the map")
            if not rows:
                raise TrainingProblem("No picture is full enough. Allow more empty area, or choose a smaller size.")
            info = {
                **source.about, "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "group": begin, "images": len(rows), "left_out": len(tiles) - len(rows), **_rows_columns(tiles),
                "gsd_cm": _gsd_cm(grid), "crs": grid.crs.to_string() if grid.crs else None,
                # map coordinates = transform * (x, y in the map's pixels): places a label on the field
                "transform": list(grid.transform)[:6], "pieces": pieces,
                # where the map, or the part inside the line, ends: what a picture has beyond that is a mirror image
                "end": [max(t.x + t.width for t in tiles), max(t.y + t.height for t in tiles)],
            }
        for (layer, form), part in parts.items():
            key = layer, form
            _write_table(part / TABLE, rows, form, info["crs"])
            (part / INFO).write_text(json.dumps({
                "name": names[key], **info, **_about(found[layer]),
                # the map's values that are 0 and 255 in the pictures
                "black_white": levels.get(layer) if form != "tif" else None,
                "shift_px": round(float(np.median(off[layer])), 2) if len(off.get(layer, ())) >= FEWEST else None,
                "size_bytes": size[key], "options": asdict(each[key])}, indent=2, ensure_ascii=False), encoding="utf-8")
        for key, part in parts.items():
            move(part, here / names[key])
    finally:
        for part in parts.values():
            shutil.rmtree(part, ignore_errors=True)
    log.info("training: %s: %d pictures each, %d left out", ", ".join(names.values()), len(rows), info["left_out"])
    return list(names.values())


def _pictures(layers: dict, pool: ThreadPoolExecutor, tile: Tile, line, options: Options,
              always: bool) -> tuple[dict[str, np.ndarray] | None, np.ndarray]:
    """The tile's picture of every map, and where in the tile all of them show
    something. No pictures when that is too little, unless they are wanted `always`."""
    first, *others = layers
    inside = _inside(line, tile)
    data, seen = _read(layers[first], tile, inside, options)
    pictures = {first: data}
    if always or not _too_empty(_filled(seen, options), options):  # else the other maps needn't be read
        for layer, (data, there) in zip(others, pool.map(lambda o: _read(layers[o], tile, inside, options), others)):
            pictures[layer], seen = data, seen & there
    return pictures if always or not _too_empty(_filled(seen, options), options) else None, seen


def _filled(seen: np.ndarray, options: Options) -> float:
    return float(seen.sum()) / options.tile_px**2


def _shifts(layers: dict, pool: ThreadPoolExecutor, pictures: dict[str, np.ndarray], seen: np.ndarray,
            options: Options, which: list[str]) -> list[tuple[str, float]]:
    """How far the plants in the pictures of these maps are off their place in
    the first map's, measured in the middle; [] when some of that is empty."""
    size = min(band_tiles.WINDOW_PX, options.tile_px)
    start = (options.tile_px - size) // 2
    middle = slice(start, start + size), slice(start, start + size)
    if seen[middle].shape != (size, size) or not seen[middle].all():
        return []

    def edges(layer: str) -> np.ndarray:
        return band_tiles.edges(pictures[layer][1 if _colours(layers[layer]) == 3 else 0][middle])  # green of a colour map

    plants = edges(next(iter(layers)))
    shifts = pool.map(lambda layer: band_tiles.shift_px(plants, edges(layer)), which)
    return [(layer, shift) for layer, shift in zip(which, shifts) if shift is not None]


def _write_table(path: Path, rows: list[list], form: str, crs: str | None) -> None:
    from rasterio.warp import transform

    # a picture without coordinates can be cut too: its table then only has the pixels
    lon, lat = transform(crs, "EPSG:4326", [r[-2] for r in rows], [r[-1] for r in rows]) if crs else ([], [])
    with path.open("w", newline="", encoding="utf-8") as fh:
        table = csv.writer(fh)
        table.writerow(["file", "row", "column", "x", "y", "width", "height", "filled_percent",
                        "centre_map_x", "centre_map_y", "centre_longitude", "centre_latitude"])
        table.writerows([f"{r[0]}.{form}", *r[1:-2],
                         *((round(r[-2], 3), round(r[-1], 3), round(lon[i], 8), round(lat[i], 8))
                           if crs else ("",) * 4)] for i, r in enumerate(rows))


def _about(path: Path) -> dict:
    """The map a set was cut from. Its pixels are larger than the pictures' when it was enlarged."""
    import rasterio

    with rasterio.open(path) as src:
        return {"map": path.name, "map_gsd_cm": _gsd_cm(src)}


# ---------------------------------------------------------------------------
# the sets on disk
# ---------------------------------------------------------------------------


def folders(root: Path) -> list[Path]:
    """Those of the finished sets."""
    return sorted(path.parent for path in root.glob(f"*/{INFO}") if path.parent.suffix not in UNFINISHED) \
        if root.is_dir() else []


def group_of(folder: Path, info: dict) -> str:
    """What the names of the set's pictures begin with; sets with the same group have the same pictures."""
    return info.get("group") or re.sub(r"_r\d+_c\d+\.\w+$", "", _files(folder)[0])


def _files(folder: Path) -> list[str]:
    with (folder / TABLE).open(newline="", encoding="utf-8") as fh:
        return [row["file"] for row in csv.DictReader(fh)]


def sets(root: Path) -> list[dict]:
    """The sets in this folder. Those with the same `group` hold the same
    pictures of different maps or file types; the newest group comes first."""
    out = []
    for folder in folders(root):
        try:
            info = json.loads((folder / INFO).read_text(encoding="utf-8"))
            files = _files(folder)
            there = set(os.listdir(folder / IMAGES))
            every = max(1, len(files) / SAMPLES)
            out.append({**{k: info[k] for k in ("made_at", "left_out", "size_bytes", "gsd_cm", "options")},
                        "images": sum(file in there for file in files),  # somebody may have deleted some by hand
                        **{k: info.get(k) for k in ("rows", "columns", "map_gsd_cm", "shift_px")},  # not in older sets
                        "enhanced": info.get("enhanced"), "stitched": info.get("stitched"),  # by training_enhance
                        "name": folder.name, "folder": str(folder),
                        "group": group_of(folder, info),
                        "samples": [files[int(i * every)] for i in range(min(SAMPLES, len(files)))]})
        except (OSError, ValueError, LookupError, TypeError) as exc:  # edited by hand, or not one of ours
            log.warning("training: %s cannot be read: %s", folder, exc)
    newest: dict[str, str] = {}
    for made in out:
        newest[made["group"]] = max(made["made_at"], newest.get(made["group"], ""))
    out.sort(key=lambda s: (bool(s["enhanced"]), *layer_place(s["options"]["layer"]), s["options"]["format"], s["name"]))
    return sorted(out, key=lambda s: (newest[s["group"]], s["group"]), reverse=True)


def layer_place(layer: str) -> tuple[int, str]:
    """For sorting: RGB, the bands and the indices as in crop_service.LAYERS, then any others by name."""
    known = list(crop_service.LAYERS.values())
    return (0 if layer in RGB else known.index(layer) if layer in known else len(known)), layer


def together(root: Path, name: str) -> tuple[str, list[Path]]:
    """The group of this set, and the folders of all its sets (the enlarged ones are sent on their own)."""
    made = [s for s in sets(root) if not s["enhanced"] or s["name"] == name]
    group = next((s["group"] for s in made if s["name"] == name), name)
    return group, [root / s["name"] for s in made if s["group"] == group]


def find(root: Path, name: str) -> Path | None:
    """The folder of one of the sets; a name is never used as a path."""
    return next((folder for folder in folders(root) if folder.name == name), None)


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
            seen, _ = where_seen(src, data)
        step = max(1, data.shape[1] // THUMB_PX)
        data, seen = data[:3 if len(data) >= 3 else 1, ::step, ::step], seen[::step, ::step]
        layer = json.loads((folder / INFO).read_text(encoding="utf-8"))["options"]["layer"]
        kind = next((t for t, name in crop_service.LAYERS.items() if name == layer), "orthomosaic")
        picture = Image.fromarray(to_display(np.where(seen, data, 0).astype(np.float32), seen,
                                             "dsm" if kind == "dtm" else kind, dtype))
    out = io.BytesIO()
    picture.save(out, "WEBP", quality=80)
    return out.getvalue()


def read_picture(path: Path) -> np.ndarray:
    """One of a set's pictures in colours, (height, width, 3) of 0-255. Of a
    TIFF with measurements: its own lowest and highest as black and white."""
    import rasterio
    from PIL import Image

    if path.suffix != ".tif":
        return np.asarray(Image.open(path).convert("RGB"))
    with rasterio.open(path) as src:
        data = src.read()
        if src.dtypes[0] != "uint8":
            seen = where_seen(src, data)[0]
            values = data[0][seen].astype(np.float32)
            low, high = np.percentile(values, STRETCH) if values.size else (0, 1)
            data = np.where(seen, np.clip((data[:1] - low) / max(high - low, 1e-9) * 255, 0, 255), 0).astype(np.uint8)
    return np.moveaxis(data[:3] if len(data) >= 3 else np.repeat(data[:1], 3, axis=0), 0, -1)


def as_picture(path: Path) -> bytes:
    """A TIFF as WebP, in all its pixels."""
    from PIL import Image

    out = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(read_picture(path))).save(out, "WEBP", quality=92, method=2)
    return out.getvalue()


def archive_files(folders: list[Path]) -> list[tuple[str, Path]]:
    """What a ZIP of these sets holds: their folders, as they are on the disk."""
    return [(f"{folder.name}/{name}", folder / name) for folder in folders for name in (INFO, TABLE)] + [
        (f"{folder.name}/{IMAGES}/{f}", path) for folder in folders for f in _files(folder)
        if (path := folder / IMAGES / f).is_file()]


def delete(folder: Path) -> int:
    """Deletes the files the set was made with, and the folder if it is empty
    then. Returns how many other files (labels, say) were left in it."""
    for file in _files(folder):
        (folder / IMAGES / file).unlink(missing_ok=True)
    for name in (*((STITCHED, f"{STITCHED}.aux.xml") if _info(folder).get("stitched") else ()), TABLE, INFO):
        (folder / name).unlink(missing_ok=True)
    for path in (folder / IMAGES, folder):
        try:
            path.rmdir()
        except OSError:  # something is still in it
            pass
    return sum(1 for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else 0
