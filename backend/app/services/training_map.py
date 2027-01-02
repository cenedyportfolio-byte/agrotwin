"""Training OP's maps, as tiles that are drawn when somebody looks at them: the
ones pictures were cut from - the orthophoto, its bands and indices - and the
larger maps the enhanced pictures were put together to (training_enhance).

Two kinds of tiles:
- `tile`, for the page "Map": in the orthophoto's own pixels, so the pictures
  and their labels lie on it exactly, and an orthophoto without coordinates
  works too. Zoom 0 shows each of its pixels, zoom 3 every eighth; below 0 only
  an enlarged map has something to show.
- `web_tile`, for the field's own map (Cesium): the usual Web Mercator ones.

Nothing is written for them but a reduced copy of a map that has none inside
(<data>/cache/training_maps/): the whole of a large map could not be read for
every look at it. A pyramid of files, as the field map has (tile_service), would
be tens of thousands of them for each enlarged map.
"""

from __future__ import annotations

import hashlib
import io
import math
import threading
import uuid
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.config import settings
from app.services import tile_service
from app.services.storage_service import move
from app.services.training_service import (
    RGB,
    STITCHED,
    Source,
    _colours,
    _grid_layer,
    _gsd_cm,
    _info,
    folders,
    group_of,
    layer_place,
    where_seen,
)

ORTHOPHOTO = "orthophoto"  # the id of the map that is not in one of the sets
TILE = 512  # pixels of a tile's side
REDUCED = 3  # from this zoom on, a map without overviews is read from its reduced copy
FINEST_WEB_ZOOM = 27
WEB_TILE = tile_service.TILE

_reducing = threading.Lock()


def stitched(folder: Path) -> Path | None:
    """The map in the folder of an enhanced set."""
    path = folder / STITCHED
    return path if _info(folder).get("stitched") and path.is_file() else None


def maps(source: Source, group: str) -> list[dict]:
    """The maps of this group's ground: those its pictures were cut from, the
    one that gave the pixels first, and the larger ones put together from
    enhanced pictures. Each with where it lies in the orthophoto's pixels."""
    sets = [(folder, info) for folder in folders(source.root) if (info := _info(folder)) and group_of(folder, info) == group]
    cut = list(dict.fromkeys((info["options"]["kind"], info["options"]["layer"]) for _, info in sets if not info.get("enhanced")))
    # black and white as in the group's pictures, so that a map and its enhanced one can be compared
    levels = {info["options"]["layer"]: tuple(info["black_white"])
              for _, info in sorted(sets, key=lambda s: not s[1].get("enhanced")) if info.get("black_white")}
    out: list[dict] = []
    if cut:
        kind, layer = cut[0]
        grid = next((name for name in RGB if (kind, name) in source.maps), layer)
        if layer != grid and _grid_layer(source, kind, layer) != grid:
            grid = layer
        found = [_as_it_is(source, kind, name, grid, levels.get(name)) for name in dict.fromkeys((grid, *(name for _, name in cut)))]
        out = sorted(filter(None, found), key=lambda m: (m["id"] != ORTHOPHOTO, layer_place(m["layer"])))
    for folder, info in sets:
        enhanced, path, place = info.get("enhanced"), stitched(folder), info.get("stitched") or {}
        if enhanced and path is not None:
            out.append({"id": folder.name, "layer": info["options"]["layer"], "path": path, "method": enhanced["method"],
                        "scale": enhanced["scale"], "left": place["x"], "top": place["y"],
                        "width": place["width"] / enhanced["scale"], "height": place["height"] / enhanced["scale"],
                        "gsd_cm": info.get("gsd_cm"), "version": version(path), "size_bytes": place["size_bytes"]})
    return [*(m for m in out if not m["method"]),
            *sorted((m for m in out if m["method"]), key=lambda m: (layer_place(m["layer"]), m["id"]))]


def _as_it_is(source: Source, kind: str, layer: str, grid: str, levels: tuple[float, float] | None) -> dict | None:
    """A map the pictures were cut from, in its own pixels; None when it was
    deleted since, or doesn't lie straight on the one that gave the pixels.
    `levels`: the values that are black and white."""
    import rasterio
    from rasterio.errors import RasterioError

    path = source.maps.get((kind, layer))
    about = {"id": ORTHOPHOTO, "layer": layer, "path": path, "method": None, "scale": 1, "left": 0, "top": 0, "levels": levels}
    try:
        with rasterio.open(path) as src:
            if layer != grid:
                with rasterio.open(source.maps[kind, grid]) as first:
                    on_it = ~first.transform * src.transform
                    if src.crs != first.crs or max(abs(on_it.b), abs(on_it.d), abs(on_it.a - on_it.e)) > 1e-3 * on_it.a:
                        return None
                about |= {"id": f"{ORTHOPHOTO} {layer}", "scale": 1 / on_it.a, "left": on_it.c, "top": on_it.f}
            return {**about, "width": src.width / about["scale"], "height": src.height / about["scale"], "gsd_cm": _gsd_cm(src),
                    "version": "-".join([version(path), *(f"{v:g}" for v in levels or ())]), "size_bytes": path.stat().st_size}
    except (RasterioError, TypeError, LookupError, OSError):
        return None


def version(path: Path) -> str:
    """Another one when the file has changed: part of the tiles' addresses, so that a browser may keep them."""
    found = path.stat()
    return f"{found.st_mtime_ns:x}-{found.st_size:x}"


# ---------------------------------------------------------------------------
# in the orthophoto's pixels
# ---------------------------------------------------------------------------


def tile(path: Path, zoom: int, column: int, row: int, scale: float = 1, left: float = 0, top: float = 0,
         levels: tuple[float, float] | None = None) -> bytes:
    """A tile (WebP). `scale`, `left`, `top`: where the map in `path` lies: it
    has `scale` times the orthophoto's pixels, from its pixel (left, top) on.
    `levels`: the values of a band or an index that are black and white."""
    import rasterio

    side = TILE * 2.0**zoom  # of the ground it shows, in the orthophoto's pixels
    x, y, side = (column * side - left) * scale, (row * side - top) * scale, side * scale
    with rasterio.open(path) as src:
        has_overviews = len(src.overviews(1)) >= REDUCED
        width, height = src.width, src.height
    if side / TILE >= 2**REDUCED and not has_overviews:
        small = _reduced(path)
        with rasterio.open(small) as src:
            fx, fy = src.width / width, src.height / height
        return _encoded(_part(small, x * fx, y * fy, side * fx, side * fy, levels))
    return _encoded(_part(path, x, y, side, side, levels))


def _part(path: Path, x: float, y: float, width: float, height: float, levels: tuple[float, float] | None) -> np.ndarray:
    """A part of a map as a picture of TILE x TILE pixels, RGBA; transparent where there is nothing."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import Window

    out = np.zeros((TILE, TILE, 4), np.uint8)
    with rasterio.open(path) as src:
        fx, fy = TILE / width, TILE / height
        # the pixels of the tile that lie on the map
        a, b = max(0, math.ceil(-x * fx)), min(TILE, math.floor((src.width - x) * fx))
        c, d = max(0, math.ceil(-y * fy)), min(TILE, math.floor((src.height - y) * fy))
        if a >= b or c >= d:
            return out
        window = Window(x + a / fx, y + c / fy, (b - a) / fx, (d - c) / fy)
        how = Resampling.average if width > TILE else Resampling.nearest
        data = src.read(window=window, out_shape=(src.count, d - c, b - a), resampling=how)
        seen = _seen(src, data, window)
        colours = data[:3] if _colours(src) == 3 else np.repeat(data[:1], 3, axis=0)
        if data.dtype != np.uint8:
            low, high = levels or _range(str(path), path.stat().st_mtime_ns)
            colours = np.clip((np.nan_to_num(colours.astype(np.float32), nan=low) - low) / (high - low) * 255, 0, 255)
        out[c:d, a:b, :3], out[c:d, a:b, 3] = np.moveaxis(colours, 0, -1), np.where(seen, 255, 0)
    return out


def _seen(src, data: np.ndarray, window=None) -> np.ndarray:
    """Where a map shows something. `data`: its bands in `window`, maybe fewer pixels of them."""
    from rasterio.enums import MaskFlags, Resampling

    if MaskFlags.all_valid in src.mask_flag_enums[0]:  # the file has no word on what is empty
        return where_seen(src, data)[0]
    return src.dataset_mask(window=window, out_shape=data.shape[1:], resampling=Resampling.nearest) > 0


@lru_cache(maxsize=32)
def _range(path: str, mtime: int) -> tuple[float, float]:
    """The values of a map that isn't made of 0-255 that are shown black and white."""
    from app.services import training_service

    return training_service._overview(path, mtime, None)[1]


def _encoded(picture: np.ndarray) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.fromarray(picture).save(out, "WEBP", quality=88, method=2)
    return out.getvalue()


def _reduced(path: Path) -> Path:
    """An eighth of the map, with overviews; made once for each version of it."""
    import rasterio
    from rasterio.enums import Resampling

    here = settings.data_dir / "cache" / "training_maps"
    name = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    made = here / f"{name}_{version(path)}.tif"
    with _reducing:
        if made.is_file():
            return made
        here.mkdir(parents=True, exist_ok=True)
        for old in here.glob(f"{name}_*"):  # of the map as it was before
            old.unlink(missing_ok=True)
        part = here / f"{uuid.uuid4().hex}.part"
        try:
            with rasterio.open(path, num_threads="ALL_CPUS") as src:
                width, height = (max(1, math.ceil(n / 2**REDUCED)) for n in (src.width, src.height))
                shape = src.count, height, width
                data = src.read(out_shape=shape, resampling=Resampling.average)
                seen = _seen(src, data)
                profile = dict(driver="GTiff", width=width, height=height, count=src.count, dtype=data.dtype, crs=src.crs,
                               transform=src.transform * src.transform.scale(src.width / width, src.height / height),
                               tiled=True, compress="deflate")
                colours = src.colorinterp
            with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(part, "w", **profile) as dst:
                dst.colorinterp = colours
                dst.write(data)
                dst.write_mask(seen)
            with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(part, "r+") as dst:
                dst.build_overviews([2, 4, 8, 16], Resampling.average)
            move(part, made)
        finally:
            part.unlink(missing_ok=True)
    return made


# ---------------------------------------------------------------------------
# on the globe
# ---------------------------------------------------------------------------


def web_meta(path: Path) -> dict:
    """What the field map asks first of a layer (as tile_service's tilemeta.json)."""
    import rasterio
    from rasterio.warp import transform_bounds

    with rasterio.open(path) as src:
        bounds = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
        gsd = tile_service._source_gsd_m(src)
    per_pixel = 2 * math.pi * tile_service.R * math.cos(math.radians((bounds[1] + bounds[3]) / 2)) / WEB_TILE
    finest = min(FINEST_WEB_ZOOM, math.ceil(math.log2(per_pixel / gsd) - math.log2(1.05)))
    return {"layer": "enhanced", "bounds": list(bounds), "minzoom": min(tile_service.MIN_ZOOM, finest), "maxzoom": finest,
            "format": "webp", "tile_size": WEB_TILE, "scheme": "xyz", "source_gsd_m": round(gsd, 4)}


def web_tile(path: Path, zoom: int, column: int, row: int) -> bytes:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_origin
    from rasterio.vrt import WarpedVRT

    side = tile_service.tile_size_m(zoom)
    west, north = tile_service.ORIGIN + column * side, -tile_service.ORIGIN - row * side
    with rasterio.open(path) as src:
        # Web Mercator stretches the ground by this much here
        stretch = math.cosh(north / tile_service.R)
        coarser = side / WEB_TILE / stretch / tile_service._source_gsd_m(src)
        levels = [i for i, factor in enumerate(src.overviews(1)) if factor <= coarser * 1.1]
    with rasterio.open(path, **({"overview_level": levels[-1]} if levels else {})) as src, WarpedVRT(
            src, crs="EPSG:3857", transform=from_origin(west, north, side / WEB_TILE, side / WEB_TILE), width=WEB_TILE,
            height=WEB_TILE, resampling=Resampling.bilinear, add_alpha=True) as vrt:
        data = vrt.read()
    if len(data) == 2:  # grey: a band or an index
        data = data[[0, 0, 0, 1]]
    data[:3, data[3] == 0] = 0
    return _encoded(np.moveaxis(data, 0, -1))
