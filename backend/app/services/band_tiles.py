"""The bands and vegetation indices of a field on the pixel grid of its RGB map,
for Training OP (training_service).

The drone's band cameras (green, red, red edge, near infrared) have a quarter
of the RGB camera's pixels, so their maps, and the indices calculated from
them, are coarser: cut on their own they give fewer pictures of larger squares.
Here such a map is enlarged to the RGB map's pixels while it is read. The same
square then has as many pixels and shows the same ground in every map, and an
annotation drawn on one picture fits all of them. An index calculated from the
RGB map alone has its pixels already: it is read as it is.

The method is that of band_tiles.py, the script of the project's professor
(December 2026): its open_on_grid and its verify. Two things differ:
- The enlarging is cubic, not bilinear. In a test (NIR made 1.5 times coarser
  and enlarged again) it came closer to the original: 2.3 % off, not 3.2 %.
- The scale factor in a band's file is kept (training_service._save). Without
  it, an NDVI calculated from the pictures of the bands is wrong.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

import numpy as np

WINDOW_PX = 512  # the part of a picture its position is measured in
CLEAR = 0.03  # the answer of the phase correlation below which two pictures have nothing in common


class Grid(NamedTuple):
    """The pixels of a map, open or not."""

    crs: object
    transform: object  # Affine: a pixel's column and row -> the map's coordinates
    width: int
    height: int


def same_pixels(src, grid) -> bool:
    """Each pixel of `src` is one of `grid`'s: nothing to enlarge."""
    if src.crs != grid.crs:
        return False
    to_grid = ~grid.transform * src.transform
    x, y = (round(v) for v in to_grid * (0, 0))
    return np.allclose([to_grid * corner for corner in ((0, 0), (src.width, 0), (0, src.height))],
                       [(x, y), (x + src.width, y), (x, y + src.height)], rtol=0, atol=0.01)


@contextmanager
def on_grid(path: Path, grid, rough: bool = False) -> Iterator:
    """The map in `path`, read as if it had the pixels of `grid` (an open raster,
    or a Grid). `rough`: each pixel just takes the value nearest to it, for an overview."""
    import rasterio
    from rasterio.enums import ColorInterp, Resampling
    from rasterio.vrt import WarpedVRT

    with rasterio.open(path, **({"num_threads": "ALL_CPUS"} if rough else {})) as src:
        how = {"crs": grid.crs, "transform": grid.transform, "width": grid.width, "height": grid.height,
               "resampling": Resampling.nearest if rough or same_pixels(src, grid) else Resampling.cubic}
        if ColorInterp.alpha in src.colorinterp:
            pass  # its transparency is enlarged with it
        elif src.nodata is not None:
            how["src_nodata"] = how["nodata"] = src.nodata
        elif np.issubdtype(src.dtypes[0], np.floating):
            how["src_nodata"] = how["nodata"] = math.nan
        else:  # a mask inside the file, or no word on what is empty (0 can be a value): a transparency says it
            how["add_alpha"] = True
        with WarpedVRT(src, **how) as enlarged:
            yield enlarged


def edges(picture: np.ndarray) -> np.ndarray:
    """The outlines in a picture, whatever is bright or dark in it: a plant is
    dark in red and bright in near infrared, but its edge is in the same place."""
    import cv2

    smooth = cv2.GaussianBlur(picture.astype(np.float32), (0, 0), 1.5)
    return np.hypot(cv2.Sobel(smooth, cv2.CV_32F, 1, 0), cv2.Sobel(smooth, cv2.CV_32F, 0, 1))


def shift_px(a: np.ndarray, b: np.ndarray) -> float | None:
    """How far the second picture's edges() lie from the first's, in pixels.
    None when the two can't be compared (bare soil, say)."""
    import cv2

    (dx, dy), clear = cv2.phaseCorrelate(a, b, cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F))
    return math.hypot(dx, dy) if clear > CLEAR else None
