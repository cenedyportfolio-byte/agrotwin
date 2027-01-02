"""Training OP: makes the cut pictures of an orthophoto larger and clearer
(training_upscale), and puts them together again to one map.

    <the sets>/<orthophoto>_RGB_LocalSR_x2/
        images/<orthophoto>_r003_c005.jpg   the same pictures under the same names, 2 or 4 times larger
        tiles.csv, dataset.json             as of every set, in the pixels of the larger map
        stitched.tif                        all of them put together, with the map's coordinates

- Only the colour photos. Bands and vegetation indices are measurements, which
  a network would falsify; they were enlarged to the photos' pixels already.
- A picture shows the same ground as the one it was made from, so a label fits
  both (training_labels keeps them once, for all sets of the same squares).
- The network sees what lies around a picture, from the pictures next to it:
  where they meet in the stitched map, no line shows.
- The orthophoto and the sets that are there are only read.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import os
import shutil
from collections import OrderedDict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from app.services import limits, training_jobs
from app.services.training_service import (
    IMAGES,
    INFO,
    MIN_FREE_BYTES,
    PLAIN,
    RGB,
    STITCHED,
    TABLE,
    TrainingProblem,
    _info,
    _write_table,
    folders,
    group_of,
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


def photos(root: Path, group: str) -> Path | None:
    """The set the larger pictures are made from: the group's colour photos,
    as TIFF where there are some (nothing was lost in them), else PNG or JPG."""
    import rasterio

    found = {}
    for folder in folders(root):
        info = _info(folder)
        if info and group_of(folder, info) == group and not info.get("enhanced") and info["options"]["layer"] in RGB:
            found[info["options"]["format"]] = folder
    for form in ("tif", "png", "jpg"):
        if form in found and (first := next((found[form] / IMAGES).glob(f"*.{form}"), None)):
            with rasterio.open(first) as src:
                if src.count >= 3 and src.dtypes[0] == "uint8":
                    return found[form]
    return None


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
        """This part of the map, (height, width, 3), and where the pictures show something of it."""
        out, seen = np.zeros((height, width, 3), np.uint8), np.zeros((height, width), bool)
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
            return np.moveaxis(data[:3], 0, -1).copy(), seen
        from PIL import Image

        picture = np.asarray(Image.open(path).convert("RGB"))
        black = (picture <= PLAIN).all(axis=2).astype(np.uint8)  # empty; a few dark pixels in the crop are not
        return picture, cv2.morphologyEx(black, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)) == 0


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
    busy = training_jobs.flight_on_gpu()
    if busy and method in METHODS and METHODS[method].needs_gpu:
        raise TrainingProblem(f"{METHODS[method].title} has to wait: {busy}.")
    size = min(size, COMPARED_PX, pictures.size)
    left = int(row["x"]) + min(max(0, x), pictures.size - size)
    top = int(row["y"]) + min(max(0, y), pictures.size - size)
    with Enlarger(method, scale, on_gpu=not busy) as enlarge:
        m = enlarge.around
        picture, _ = pictures.read(left - m, top - m, size + 2 * m, size + 2 * m)
        large = enlarge(picture, around=m)
    out = io.BytesIO()
    Image.fromarray(large).save(out, "WEBP", quality=95, method=2)
    return out.getvalue()


# ---------------------------------------------------------------------------
# making a set of larger pictures
# ---------------------------------------------------------------------------


def name_of(folder: Path, method: str, scale: int) -> str:
    """The set's name, after the group's pictures for labelling: <orthophoto>_RGB_LocalSR_x2."""
    group = group_of(folder, _info(folder))
    beside = [f for f in folders(folder.parent) if (other := _info(f)) and group_of(f, other) == group
              and not other.get("enhanced") and other["options"]["layer"] in RGB]
    base = next((f for form in ("jpg", "png") for f in beside if _info(f)["options"]["format"] == form), folder)
    return f"{base.name}_{METHODS[method].name}_x{scale}"


def check(root: Path, group: str, method: str, scale: int) -> tuple[Path, str]:
    """The set to enlarge and the name of the new one; TrainingProblem if it can't be made."""
    from app.services import training_models

    folder = photos(root, group)
    if folder is None:
        raise TrainingProblem("Only colour photos can be enhanced, and there are none among these images. Bands and "
                              "vegetation indices hold measurements: an AI that paints would falsify them.")
    if method not in METHODS:
        raise TrainingProblem("There is no such way to enlarge.")
    if METHODS[method].model:
        training_models.need(METHODS[method].model)
    name = name_of(folder, method, scale)
    if (root / name).exists():
        raise TrainingProblem(f"{name} is there already. Delete it first to make it again.")
    if Pictures(folder).size * scale > LONGEST_JPEG:
        raise TrainingProblem("The images would be too large. Choose 2 times, or cut smaller images.")
    return folder, name


def make(root: Path, group: str, method: str, scale: int, form: str = "jpg", quality: int = 95) -> dict:
    """Enlarges every picture of the group and puts them together. The folder
    shows up only when it is complete. Returns its name and what is in it."""
    from PIL import Image

    folder, name = check(root, group, method, scale)
    for old in root.glob(f"*{MAKING}"):  # left by a run that was cut off: one such job runs at a time
        shutil.rmtree(old, ignore_errors=True)
    part = root / f"{name}{MAKING}"
    pictures = Pictures(folder)
    info, size = pictures.info, pictures.size
    rows = sorted(pictures.rows, key=lambda row: (int(row["y"]), int(row["x"])))
    places = [(int(row["x"]), int(row["y"])) for row in rows]
    table: list[list] = []
    written = 0

    def save(large: np.ndarray, file: Path) -> int:
        picture = Image.fromarray(large)
        if form == "png":
            picture.save(file, "PNG", compress_level=3)
        else:
            picture.save(file, "JPEG", quality=quality, subsampling=0)
        return file.stat().st_size

    try:
        (part / IMAGES).mkdir(parents=True)
        where = _placed(info, pictures.left, pictures.top, scale)
        right, bottom = pictures.right - pictures.left, pictures.bottom - pictures.top
        with Enlarger(method, scale) as enlarge, ThreadPoolExecutor(2) as pool, _one_map(
                part / STITCHED, right * scale, bottom * scale, info.get("crs"), where,
                [((x - pictures.left) * scale, (y - pictures.top) * scale, size * scale) for x, y in places]) as stitched:
            m, saving = enlarge.around, []
            for i, (row, (x, y)) in enumerate(zip(rows, places), 1):
                if shutil.disk_usage(root).free < MIN_FREE_BYTES:
                    raise TrainingProblem("Stopped: the disk with AgroTwin's data is almost full.")
                picture, seen = pictures.read(x - m, y - m, size + 2 * m, size + 2 * m)
                large = enlarge(picture, around=m)
                there = _larger_mask(seen, scale, m)
                large[~there] = 0
                stem = Path(row["file"]).stem
                saving.append(pool.submit(save, large, part / IMAGES / f"{stem}.{form}"))
                stitched.paste((x - pictures.left) * scale, (y - pictures.top) * scale, large, there)
                table.append([stem, int(row["row"]), int(row["column"]), x * scale, y * scale, size * scale, size * scale,
                              float(row["filled_percent"]), *_centre(info, x + size / 2, y + size / 2)])
                while len(saving) > 4:
                    written += saving.pop(0).result()
                training_jobs.report(i, len(rows), "images")
            written += sum(file.result() for file in saving)
        training_jobs.next_step()
        _add_overviews(part / STITCHED)
        _write_table(part / TABLE, table, form, info.get("crs"))
        gsd = info.get("gsd_cm")
        about = {
            **info, "name": name, "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "images": len(table),
            "gsd_cm": gsd and gsd / scale, "transform": list(_placed(info, 0, 0, scale))[:6], "size_bytes": written,
            "options": {**info["options"], "format": form, "quality": quality},  # tile_px: of the pictures it was made from
            "enhanced": {"method": method, "scale": scale, "from": folder.name},
            # its top left corner is pixel (x, y) of the map the pictures were cut from
            "stitched": {"x": pictures.left, "y": pictures.top, "width": right * scale, "height": bottom * scale,
                         "size_bytes": (part / STITCHED).stat().st_size}}
        about.pop("end", None)
        (part / INFO).write_text(json.dumps(about, indent=2, ensure_ascii=False), encoding="utf-8")
        training_jobs.check()
        os.replace(part, root / name)
    finally:
        shutil.rmtree(part, ignore_errors=True)
    log.info("training: %s: %d pictures, %d x %d px together", name, len(table), right * scale, bottom * scale)
    return {"name": name, "images": len(table)}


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
            whole = self._open.setdefault(block, np.zeros((bottom - top, right - left, 4), np.uint8))
            here, new = whole[a - top:b - top, c - left:d - left], seen[its]
            here[new, :3], here[new, 3] = picture[its][new], 255
            if not self._missing[block]:
                self._write(block, whole[..., :3], whole[..., 3] > 0)
                del self._open[block]

    def _write(self, block: tuple[int, int], picture: np.ndarray, seen: np.ndarray) -> None:
        from rasterio.windows import Window

        self._written.add(block)
        if seen.any():
            window = Window(block[1] * BLOCK, block[0] * BLOCK, seen.shape[1], seen.shape[0])
            self._dst.write(np.moveaxis(picture, -1, 0), window=window)
            self._dst.write_mask(seen, window=window)


@contextmanager
def _one_map(path: Path, width: int, height: int, crs: str | None, transform,
             squares: list[tuple[int, int, int]]) -> Iterator[_Blocks]:
    """A new, empty map to paste these squares (x, y, size) into."""
    import rasterio

    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(
            path, "w", driver="GTiff", width=width, height=height, count=3, dtype="uint8", crs=crs, transform=transform,
            tiled=True, blockxsize=BLOCK, blockysize=BLOCK, interleave="pixel", photometric="YCBCR", compress="JPEG",
            jpeg_quality=STITCH_QUALITY, sparse_ok=True, num_threads="ALL_CPUS", BIGTIFF="YES") as dst:
        yield _Blocks(dst, squares)


def _add_overviews(path: Path) -> None:
    """Smaller copies inside the file, so that zoomed out it is shown at once."""
    import rasterio
    from rasterio.enums import Resampling

    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True, GDAL_NUM_THREADS="ALL_CPUS"), rasterio.open(path, "r+") as dst:
        levels = [2**i for i in range(1, 12) if max(dst.width, dst.height) / 2**i >= BLOCK / 2]
        if levels:
            dst.build_overviews(levels, Resampling.average)
