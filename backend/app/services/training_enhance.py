"""Training OP: makes the cut pictures of an orthophoto larger and clearer
(training_upscale), and puts them together again to one map.

    <the sets>/<orthophoto>_RGB_LocalSR_x2/
        images/<orthophoto>_r003_c005.jpg   the same pictures under the same names, 2 or 4 times larger
        tiles.csv, dataset.json             as of every set, in the pixels of the larger map
        stitched.tif                        all of them put together, with the map's coordinates
    <the sets>/<orthophoto>_NDVI_LocalSR_x2/, <orthophoto>_NDVI_TIF_LocalSR_x2/
                                            a band or an index: as pictures, and with its values as TIFF (no stitched.tif)

- Of the photos a network may draw what it likes. Bands and vegetation indices
  are measurements: of each pixel the mean of what is made of it stays its value
  (Enlarger.values), and only how it is spread over the smaller pixels is new.
- All layers enlarged as many times fit on each other, as the cut ones do.
- A picture shows the same ground as the one it was made from, so a label fits
  both (training_labels keeps them once, for all sets of the same squares).
- The network sees what lies around a picture, taken from those next to it:
  where they meet in the stitched map, no line shows.
- The orthophoto and the sets that are there are only read.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import re
import shutil
from collections import OrderedDict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from app.services import limits, training_jobs
from app.services.storage_service import move
from app.services.training_service import (
    IMAGES,
    INFO,
    MIN_FREE_BYTES,
    PLAIN,
    RGB,
    STITCHED,
    STRETCH,
    TABLE,
    TrainingProblem,
    _alpha_band,
    _info,
    _write_table,
    folders,
    group_of,
    layer_place,
    where_seen,
)
from app.services.training_upscale import METHODS, Enlarger

log = logging.getLogger(__name__)

MAKING = ".making"  # the end of the folder's name until the set is complete (training_service.UNFINISHED)
BLOCK = 512  # the squares a stitched map is stored in
STITCH_QUALITY = 90  # of the JPEG compression in it
LONGEST_JPEG = 65_500  # pixels: no JPEG can be larger
KEPT_BYTES = 1_500_000_000  # of pictures that were read, for those next to them
COMPARED_PX = 384  # the largest part of a picture that is enlarged for comparing
FORMATS = ("jpg", "png")


# ---------------------------------------------------------------------------
# the cut pictures, as one map again
# ---------------------------------------------------------------------------


def layers(root: Path, group: str) -> list[str]:
    """What the group's pictures show: the photos first, then the bands and the indices."""
    found = {info["options"]["layer"] for folder in folders(root)
             if (info := _info(folder)) and group_of(folder, info) == group and not info.get("enhanced")}
    return sorted(found, key=lambda layer: (layer not in RGB, *layer_place(layer)))


def source_of(root: Path, group: str, layer: str) -> Path | None:
    """The set the larger pictures of a layer are made from: as TIFF where
    there is one (nothing was lost in it), else PNG or JPG."""
    found = {}
    for folder in folders(root):
        info = _info(folder)
        if info and group_of(folder, info) == group and not info.get("enhanced") and info["options"]["layer"] == layer:
            found[info["options"]["format"]] = folder
    return next((found[form] for form in ("tif", "png", "jpg")
                 if form in found and next((found[form] / IMAGES).glob(f"*.{form}"), None)), None)


def photos(root: Path, group: str) -> Path | None:
    """The same for the colour photos; None when the group has none."""
    found = next((folder for layer in RGB if (folder := source_of(root, group, layer))), None)
    return found if found and _in_colours(next((found / IMAGES).glob(f"*.{_info(found)['options']['format']}"))) else None


def _in_colours(picture: Path) -> bool:
    import rasterio

    with rasterio.open(picture) as src:
        return src.count >= 3 and src.dtypes[0] == "uint8"


class Pictures:
    """The pictures of a set where they lie in the map. `read` gives any part
    of it, from as many of them as it takes."""

    def __init__(self, folder: Path):
        self.folder, self.info = folder, _info(folder)
        self.size: int = self.info["options"]["tile_px"]
        with (folder / TABLE).open(newline="", encoding="utf-8") as fh:
            self.rows = list(csv.DictReader(fh))
        self.rows = [row for row in self.rows if (folder / IMAGES / row["file"]).is_file()]
        if not self.rows:
            raise TrainingProblem("The images of this set are not there any more.")
        self.colours = _in_colours(folder / IMAGES / self.rows[0]["file"])  # else: one band of measurements
        self._at = {(int(row["x"]), int(row["y"])): row["file"] for row in self.rows}
        self._columns, self._lines = (sorted({place[i] for place in self._at}) for i in (0, 1))
        self._kept: OrderedDict[str, tuple[np.ndarray, np.ndarray]] = OrderedDict()
        room = limits.ram_room()
        self._keep = KEPT_BYTES if room is None else min(KEPT_BYTES, room // 3)
        right, bottom = self._columns[-1] + self.size, self._lines[-1] + self.size
        end = self.info.get("end")  # what lies beyond it is only a mirror image; not known of older sets
        self.left, self.top = self._columns[0], self._lines[0]
        self.right, self.bottom = (min(right, end[0]), min(bottom, end[1])) if end else (right, bottom)

    def read(self, x: int, y: int, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
        """This part of the map, (height, width, 3) of 0-255 or (height, width)
        of measurements, and where the pictures show something of it."""
        out = np.zeros((height, width, 3), np.uint8) if self.colours else np.zeros((height, width), np.float32)
        seen = np.zeros((height, width), bool)
        for top in self._lines:
            for left in self._columns:
                a, b = max(x, left), min(x + width, left + self.size)
                c, d = max(y, top), min(y + height, top + self.size)
                if a < b and c < d and (left, top) in self._at:
                    picture, there = self._picture(self._at[left, top])
                    here = slice(c - y, d - y), slice(a - x, b - x)
                    its = slice(c - top, d - top), slice(a - left, b - left)
                    new = there[its] & ~seen[here]
                    out[here][new] = picture[its][new]
                    seen[here] |= new
        return out, seen

    def _picture(self, file: str) -> tuple[np.ndarray, np.ndarray]:
        if file in self._kept:
            self._kept.move_to_end(file)
            return self._kept[file]
        while self._kept and sum(p.nbytes + s.nbytes for p, s in self._kept.values()) > self._keep:
            self._kept.popitem(last=False)
        self._kept[file] = self._load(self.folder / IMAGES / file)
        return self._kept[file]

    def _load(self, path: Path) -> tuple[np.ndarray, np.ndarray]:
        import cv2
        import rasterio

        if path.suffix == ".tif":
            with rasterio.open(path) as src:
                data = src.read()
                seen, _ = where_seen(src, data)
            return (np.moveaxis(data[:3], 0, -1).copy() if self.colours else data[0].astype(np.float32)), seen
        from PIL import Image

        picture = np.asarray(Image.open(path).convert("RGB" if self.colours else "L"))
        # black is empty; a few dark pixels in the crop are not
        black = ((picture <= PLAIN).all(axis=2) if self.colours else picture <= PLAIN).astype(np.uint8)
        return (picture if self.colours else picture.astype(np.float32)), \
            cv2.morphologyEx(black, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)) == 0

    def forget(self) -> None:
        """Gives back the memory of the pictures that were read."""
        self._kept.clear()

    def black_white(self) -> tuple[float, float]:
        """The measurements that are black and white in pictures: those of the
        set of pictures beside this one, else found here in the same way."""
        if self.info["options"]["format"] != "tif":
            return 0.0, 255.0
        group, layer = group_of(self.folder, self.info), self.info["options"]["layer"]
        for folder in folders(self.folder.parent):
            other = _info(folder)
            if other.get("black_white") and other["options"]["layer"] == layer and group_of(folder, other) == group:
                return tuple(other["black_white"])
        some = []
        for row in self.rows[::max(1, len(self.rows) // 60)]:
            values, seen = self._load(self.folder / IMAGES / row["file"])
            some.append(values[::8, ::8][seen[::8, ::8]])
        every = np.concatenate(some)
        low, high = np.percentile(every, STRETCH) if every.size else (0, 1)
        return float(low), float(high) if high > low else float(low) + 1


# ---------------------------------------------------------------------------
# comparing the ways to enlarge
# ---------------------------------------------------------------------------


def compare(folder: Path, file: str, method: str, scale: int, x: int, y: int, size: int) -> bytes:
    """A part of one picture, enlarged: what `make` would give there (WebP)."""
    import io

    from PIL import Image

    pictures = Pictures(folder)
    row = next((row for row in pictures.rows if Path(row["file"]).stem == Path(file).stem), None)
    if row is None:
        raise TrainingProblem("There is no such image in this set.")
    _fits(pictures, method)
    busy = training_jobs.flight_on_gpu()
    if busy and method in METHODS and METHODS[method].needs_gpu:
        raise TrainingProblem(f"{METHODS[method].title} has to wait: {busy}.")
    size = min(size, COMPARED_PX, pictures.size)
    left = int(row["x"]) + min(max(0, x), pictures.size - size)
    top = int(row["y"]) + min(max(0, y), pictures.size - size)
    with Enlarger(method, scale, on_gpu=not busy) as enlarge:
        m = enlarge.around
        picture, seen = pictures.read(left - m, top - m, size + 2 * m, size + 2 * m)
        if pictures.colours:
            large = enlarge(picture, around=m)
        else:
            levels = pictures.black_white()
            large = _grey(enlarge.values(_filled(picture, seen), *levels, around=m), levels)
            large[~_larger_mask(seen, scale, m)] = 0
    out = io.BytesIO()
    Image.fromarray(large).save(out, "WEBP", quality=95, method=2)
    return out.getvalue()


# ---------------------------------------------------------------------------
# making a set of larger pictures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Work:
    """Larger pictures of one layer that can be made."""

    layer: str
    folder: Path  # the set they are made from
    pictures: str | None  # the new set's name; None: it is there already
    values: str | None  # of the one with the measurements, as TIFF; None: nobody wants it, or it is there


def _names(folder: Path, method: str, scale: int) -> tuple[str, str]:
    """What the sets made from this one are called: <orthophoto>_RGB_LocalSR_x2
    after the group's pictures for labelling, and <orthophoto>_NDVI_TIF_LocalSR_x2."""
    info = _info(folder)
    beside = [f for f in folders(folder.parent) if (other := _info(f)) and group_of(f, other) == group_of(folder, info)
              and not other.get("enhanced") and other["options"]["layer"] == info["options"]["layer"]]
    base = next((f.name for form in ("jpg", "png") for f in beside if _info(f)["options"]["format"] == form), None)
    if base is None:
        base = folder.name if info["options"]["layer"] in RGB else re.sub(r"_TIF(?=(_\d+)?$)", "", folder.name)
    return tuple(f"{name}_{METHODS[method].name}_x{scale}" for name in (base, folder.name))


def _fits(pictures: Pictures, method: str) -> None:
    if METHODS.get(method) and METHODS[method].paints and not pictures.colours:
        raise TrainingProblem(f"{METHODS[method].title} paints details of its own, so it is only for photos. Use LocalSR for "
                              "bands and indices: it keeps what was measured.")


def check(root: Path, group: str, method: str, scale: int, wanted: list[str] | None = None, values: bool = False) -> list[Work]:
    """What there is to make of these layers (None: of the photos, or of all
    when there are none); a TrainingProblem when it can't be, or is there.
    `values`: of bands and indices also a set with their measurements."""
    from app.services import training_models

    there = layers(root, group)
    if method not in METHODS:
        raise TrainingProblem("There is no such way to enlarge.")
    if not there:
        raise TrainingProblem("The images are not there any more.")
    out, made = [], ""
    for layer in dict.fromkeys(wanted if wanted is not None else [la for la in there if la in RGB][:1] or there):
        folder = source_of(root, group, layer) if layer in there else None
        if folder is None:
            raise TrainingProblem(f"There are no {layer or 'RGB'} images among these any more.")
        pictures = Pictures(folder)
        _fits(pictures, method)
        if pictures.size * scale > LONGEST_JPEG:
            raise TrainingProblem("The images would be too large. Choose 2 times, or cut smaller images.")
        shown, measured = _names(folder, method, scale)
        wants_values = values and not pictures.colours and pictures.info["options"]["format"] == "tif"
        work = Work(layer, folder, None if (root / shown).exists() else shown,
                    measured if wants_values and not (root / measured).exists() else None)
        if work.pictures or work.values:
            out.append(work)
        made = made or shown
    if METHODS[method].model:
        training_models.need(METHODS[method].model)
    if not out:
        raise TrainingProblem(f"{made} is there already. Delete it first to make it again." if made else "Choose what to enhance.")
    return out


def make(root: Path, group: str, method: str, scale: int, form: str = "jpg", quality: int = 95,
         wanted: list[str] | None = None, values: bool = False) -> dict:
    """Enlarges every picture of these layers, and puts each layer together. A
    folder shows up only when it is complete; those stay when the job is
    stopped later. Returns how many sets and pictures it made."""
    todo = check(root, group, method, scale, wanted, values)
    for old in root.glob(f"*{MAKING}"):  # left by a run that was cut off: one such job runs at a time
        shutil.rmtree(old, ignore_errors=True)
    sets = [(work, Pictures(work.folder)) for work in todo]
    done, total = 0, sum(len(pictures.rows) for _, pictures in sets)
    with Enlarger(method, scale) as enlarge:
        for work, pictures in sets:
            _make(root, work, pictures, enlarge, method, form, quality, done, total)
            done += len(pictures.rows)
            pictures.forget()
    names = [name for work in todo for name in (work.pictures, work.values) if name]
    return {"name": names[0], "sets": len(names), "images": total}


def _make(root: Path, work: Work, pictures: Pictures, enlarge: Enlarger, method: str, form: str, quality: int,
          done: int, total: int) -> None:
    from PIL import Image

    info, size, scale, m = pictures.info, pictures.size, enlarge.scale, enlarge.around
    rows = sorted(pictures.rows, key=lambda row: (int(row["y"]), int(row["x"])))
    places = [(int(row["x"]), int(row["y"])) for row in rows]
    levels = None if pictures.colours else pictures.black_white()
    parts = {name: root / f"{name}{MAKING}" for name in (work.pictures, work.values) if name}
    shown, measured = parts.get(work.pictures), parts.get(work.values)
    table: list[list] = []
    written = dict.fromkeys(parts, 0)

    def save(large: np.ndarray, file: Path) -> tuple[str, int]:
        picture = Image.fromarray(large)
        if form == "png":
            picture.save(file, "PNG", compress_level=3)
        else:
            picture.save(file, "JPEG", quality=quality, subsampling=0)
        return work.pictures, file.stat().st_size

    def save_values(large: np.ndarray, there: np.ndarray, like: Path, file: Path) -> tuple[str, int]:
        _write_values(large, there, like, file, scale)
        return work.values, file.stat().st_size

    try:
        for part in parts.values():
            (part / IMAGES).mkdir(parents=True)
        where = _placed(info, pictures.left, pictures.top, scale)
        right, bottom = pictures.right - pictures.left, pictures.bottom - pictures.top
        map_of_all = _one_map(
            shown / STITCHED, right * scale, bottom * scale, 3 if pictures.colours else 1, info.get("crs"), where,
            [((x - pictures.left) * scale, (y - pictures.top) * scale, size * scale) for x, y in places]) if shown else nullcontext()
        with ThreadPoolExecutor(2) as pool, map_of_all as stitched:
            saving = []
            for i, (row, (x, y)) in enumerate(zip(rows, places), 1):
                if shutil.disk_usage(root).free < MIN_FREE_BYTES:
                    raise TrainingProblem("Stopped: the disk with AgroTwin's data is almost full.")
                picture, seen = pictures.read(x - m, y - m, size + 2 * m, size + 2 * m)
                there = _larger_mask(seen, scale, m)
                stem = Path(row["file"]).stem
                if pictures.colours:
                    large = enlarge(picture, around=m)
                else:
                    large = enlarge.values(_filled(picture, seen), *levels, around=m)
                    if measured:
                        saving.append(pool.submit(save_values, large, there, work.folder / IMAGES / row["file"],
                                                  measured / IMAGES / f"{stem}.tif"))
                    large = _grey(large, levels)
                if shown:
                    large[~there] = 0
                    saving.append(pool.submit(save, large, shown / IMAGES / f"{stem}.{form}"))
                    stitched.paste((x - pictures.left) * scale, (y - pictures.top) * scale, large, there)
                table.append([stem, int(row["row"]), int(row["column"]), x * scale, y * scale, size * scale, size * scale,
                              float(row["filled_percent"]), *_centre(info, x + size / 2, y + size / 2)])
                while len(saving) > 4 or i == len(rows) and saving:
                    name, bytes_ = saving.pop(0).result()
                    written[name] += bytes_
                training_jobs.report(done + i, total, "images")
        if shown:
            training_jobs.report(done + len(rows), total, said="Getting the map ready to look at")
            _add_overviews(shown / STITCHED)
        gsd = info.get("gsd_cm")
        for name, part in parts.items():
            as_values = part is measured
            _write_table(part / TABLE, table, "tif" if as_values else form, info.get("crs"))
            about = {
                **info, "name": name, "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "images": len(table),
                "gsd_cm": gsd and gsd / scale, "transform": list(_placed(info, 0, 0, scale))[:6], "size_bytes": written[name],
                # tile_px: of the pictures it was made from
                "options": {**info["options"], **({"format": "tif"} if as_values else {"format": form, "quality": quality})},
                "black_white": None if as_values or levels is None else levels if info["options"]["format"] == "tif" else info.get("black_white"),
                "enhanced": {"method": method, "scale": scale, "from": work.folder.name},
                # its top left corner is pixel (x, y) of the map the pictures were cut from
                "stitched": None if as_values else {
                    "x": pictures.left, "y": pictures.top, "width": right * scale, "height": bottom * scale,
                    "size_bytes": (part / STITCHED).stat().st_size}}
            about.pop("end", None)
            (part / INFO).write_text(json.dumps(about, indent=2, ensure_ascii=False), encoding="utf-8")
        training_jobs.check()
        for name, part in parts.items():
            move(part, root / name)
    finally:
        for part in parts.values():
            shutil.rmtree(part, ignore_errors=True)
    log.info("training: %s: %d pictures, %d x %d px together", ", ".join(parts), len(table), right * scale, bottom * scale)


def _grey(values: np.ndarray, levels: tuple[float, float]) -> np.ndarray:
    """Measurements as a picture, like the cut ones (training_service._picture)."""
    low, high = levels
    return (np.clip((values - low) / (high - low), 0, 1) * 255).round().astype(np.uint8)


def _filled(values: np.ndarray, seen: np.ndarray) -> np.ndarray:
    """Measurements with what is empty filled by the nearest ones: else the
    edge of the field would be sharpened into them."""
    import cv2

    if seen.all() or not seen.any():
        return values
    nearest = cv2.distanceTransformWithLabels((~seen).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)[1]
    known = np.zeros(nearest.max() + 1, values.dtype)
    known[nearest[seen]] = values[seen]
    return known[nearest]


def _write_values(large: np.ndarray, there: np.ndarray, like: Path, file: Path, scale: int) -> None:
    """A TIFF as `like`, the picture it was made from, with the larger one's values and pixels."""
    import rasterio

    with rasterio.open(like) as src:
        kind, alpha = np.dtype(src.dtypes[0]), _alpha_band(src)
        whole = kind.kind in "iu"
        empty = src.nodata if src.nodata is not None else 0 if whole else np.nan
        data = np.where(there, np.rint(large) if whole else large, empty)
        if whole:
            data = np.clip(data, np.iinfo(kind).min, np.iinfo(kind).max)
        with rasterio.open(
                file, "w", driver="GTiff", width=large.shape[1], height=large.shape[0], count=src.count, dtype=kind, crs=src.crs,
                transform=src.transform * rasterio.Affine.scale(1 / scale), nodata=src.nodata, compress="deflate",
                predictor=2 if whole else 3, interleave="band") as dst:
            dst.colorinterp, dst.scales, dst.offsets = src.colorinterp, src.scales, src.offsets
            for band in range(1, src.count + 1):
                dst.write(np.where(there, src.read(alpha).max(), 0).astype(kind) if band == alpha else data.astype(kind), band)
                if src.descriptions[band - 1]:
                    dst.set_band_description(band, src.descriptions[band - 1])


def _larger_mask(seen: np.ndarray, scale: int, around: int) -> np.ndarray:
    """Where a picture shows something, in the pixels of the larger one; the
    field line stays a line there, not stairs."""
    import cv2

    edge = around * scale
    if seen.all():
        return np.ones(tuple(n * scale - 2 * edge for n in seen.shape), bool)
    large = cv2.resize(seen.astype(np.uint8) * 255, (seen.shape[1] * scale, seen.shape[0] * scale),
                       interpolation=cv2.INTER_LINEAR) > 127
    return large[edge:large.shape[0] - edge, edge:large.shape[1] - edge]


def _placed(info: dict, x: int, y: int, scale: int):
    """Pixels of a map `scale` times larger, whose first one lies at (x, y), -> the map's coordinates."""
    import rasterio

    return rasterio.Affine(*info["transform"]) * rasterio.Affine.translation(x, y) * rasterio.Affine.scale(1 / scale)


def _centre(info: dict, x: float, y: float) -> tuple[float, float]:
    import rasterio

    return rasterio.Affine(*info["transform"]) * (x, y)


# ---------------------------------------------------------------------------
# putting them together
# ---------------------------------------------------------------------------


class _Blocks:
    """Writes pictures into one large GeoTIFF, in the squares (blocks) it is
    stored in. One that lies inside a picture is written at once, and only
    those where pictures meet are kept until all of them were there: writing a
    block twice would leave its first version in the file."""

    def __init__(self, dst, squares: list[tuple[int, int, int]]):
        self._dst = dst
        self._written: set[tuple[int, int]] = set()
        self._open: dict[tuple[int, int], np.ndarray] = {}
        self._missing: dict[tuple[int, int], int] = {}  # pictures that are still to come
        for x, y, size in squares:
            for block in self._under(x, y, size, size):
                self._missing[block] = self._missing.get(block, 0) + 1

    def _under(self, x: int, y: int, width: int, height: int) -> Iterator[tuple[int, int]]:
        for row in range(y // BLOCK, math.ceil(min(y + height, self._dst.height) / BLOCK)):
            for column in range(x // BLOCK, math.ceil(min(x + width, self._dst.width) / BLOCK)):
                yield row, column

    def paste(self, x: int, y: int, picture: np.ndarray, seen: np.ndarray) -> None:
        height, width = seen.shape
        picture = picture.reshape(height, width, -1)
        for block in self._under(x, y, width, height):
            self._missing[block] -= 1
            if block in self._written:
                continue
            top, left = block[0] * BLOCK, block[1] * BLOCK
            bottom, right = min(top + BLOCK, self._dst.height), min(left + BLOCK, self._dst.width)
            a, b, c, d = max(y, top), min(y + height, bottom), max(x, left), min(x + width, right)
            its = slice(a - y, b - y), slice(c - x, d - x)
            if (a, b, c, d) == (top, bottom, left, right):
                self._open.pop(block, None)
                self._write(block, picture[its], seen[its])
                continue
            whole = self._open.setdefault(block, np.zeros((bottom - top, right - left, self._dst.count + 1), np.uint8))
            here, new = whole[a - top:b - top, c - left:d - left], seen[its]
            here[new, :-1], here[new, -1] = picture[its][new], 255
            if not self._missing[block]:
                self._write(block, whole[..., :-1], whole[..., -1] > 0)
                del self._open[block]

    def _write(self, block: tuple[int, int], picture: np.ndarray, seen: np.ndarray) -> None:
        from rasterio.windows import Window

        self._written.add(block)
        if seen.any():
            window = Window(block[1] * BLOCK, block[0] * BLOCK, seen.shape[1], seen.shape[0])
            self._dst.write(np.moveaxis(picture, -1, 0), window=window)
            self._dst.write_mask(seen, window=window)


@contextmanager
def _one_map(path: Path, width: int, height: int, bands: int, crs: str | None, transform,
             squares: list[tuple[int, int, int]]) -> Iterator[_Blocks]:
    """A new, empty map in colours (3 bands) or grey (1) to paste these squares (x, y, size) into."""
    import rasterio

    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(
            path, "w", driver="GTiff", width=width, height=height, count=bands, dtype="uint8", crs=crs, transform=transform,
            tiled=True, blockxsize=BLOCK, blockysize=BLOCK, interleave="pixel", compress="JPEG",
            **({"photometric": "YCBCR"} if bands == 3 else {}), jpeg_quality=STITCH_QUALITY, sparse_ok=True, num_threads="ALL_CPUS", BIGTIFF="YES") as dst:
        yield _Blocks(dst, squares)


def _add_overviews(path: Path) -> None:
    """Smaller copies inside the file, so that zoomed out it is shown at once."""
    import rasterio
    from rasterio.enums import Resampling

    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True, GDAL_NUM_THREADS="ALL_CPUS"), rasterio.open(path, "r+") as dst:
        levels = [2**i for i in range(1, 12) if max(dst.width, dst.height) / 2**i >= BLOCK / 2]
        if levels:
            dst.build_overviews(levels, Resampling.average)
