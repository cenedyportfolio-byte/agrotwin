"""A small field for the tests of Training OP: an orthophoto of crop rows with
some weeds of a darker green at known places, and the NIR band of it. Importing
this puts AgroTwin's data into a folder of its own, so it comes before anything
of `app`.

The map: 1300 x 1040 pixels of 2 cm, cut into squares of 256. Its lower right
corner is empty, as an orthophoto is outside the field.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="agrotwin-training-field-"))
os.environ["AGROTWIN_DATA_DIR"] = str(TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"
os.environ["AGROTWIN_OLLAMA_BASE_URL"] = "http://127.0.0.1:9"  # nobody: the Ollama of this computer is left alone
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)

import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from rasterio import Affine  # noqa: E402
from rasterio.enums import ColorInterp  # noqa: E402

from app.database import init_db  # noqa: E402
from app.services import ollama, training_orthophotos, training_service  # noqa: E402
from app.services.training_labels import Picture, Project, Shape  # noqa: E402
from app.services.training_service import Options, Source  # noqa: E402

ollama.USUAL = ()
init_db()  # what uses the GPU looks there for a flight's map that needs it
WIDTH, HIGH, SIDE, GSD = 1300, 1040, 256, 0.02
UTM, EAST, NORTH = "EPSG:32616", 627_500.0, 3_995_600.0
PLACE = Affine.translation(EAST, NORTH) * Affine.scale(GSD, -GSD)
# the middle of each weed in the map's pixels, and how large it is
WEEDS = [(128, 120, 17), (400, 96, 15), (700, 140, 18), (1010, 100, 16), (1200, 190, 15), (90, 400, 18), (356, 380, 16),
         (640, 420, 15), (900, 380, 19), (150, 660, 16), (420, 700, 18), (690, 640, 17), (200, 900, 16), (560, 920, 18)]


def corners(x: float, y: float, size: float) -> list[tuple[float, float]]:
    """The outline of a weed: five leaves."""
    turn = np.linspace(0, 2 * np.pi, 40, endpoint=False)
    far = size * (0.78 + 0.22 * np.cos(5 * turn + x))
    return [(round(float(x + r * np.cos(t)), 2), round(float(y + r * np.sin(t)), 2)) for t, r in zip(turn, far)]


def draw() -> np.ndarray:
    """(height, width, 4): soil and straw, rows of small light plants, the weeds."""
    import cv2

    rng = np.random.default_rng(3)
    grain = cv2.GaussianBlur(rng.normal(0, 1, (HIGH, WIDTH)).astype(np.float32), (0, 0), 1.1)
    picture = np.array([150, 122, 92], np.float32) + 45 * grain[..., None]
    for y in range(12, HIGH, 34):
        for x in range(8, WIDTH, 24):
            a, b = (int(v) for v in rng.normal((x, y), 1.5))
            if all((a - wx) ** 2 + (b - wy) ** 2 > (ws + 9) ** 2 for wx, wy, ws in WEEDS):
                cv2.ellipse(picture, (a, b), (7, 4), float(rng.uniform(0, 180)), 0, 360, [112 + rng.uniform(-8, 8), 168, 74], -1)
    for x, y, size in WEEDS:
        leaf = np.zeros((HIGH, WIDTH), np.uint8)
        cv2.fillPoly(leaf, [np.round(np.array(corners(x, y, size)) * 16).astype(np.int32)], 1, shift=4)
        picture[leaf > 0] = np.array([36, 92, 44]) + 9 * grain[leaf > 0][:, None]
    there = np.full((HIGH, WIDTH), 255, np.uint8)
    there[HIGH - 300:, WIDTH - 420:] = 0
    picture = np.clip(cv2.GaussianBlur(picture, (0, 0), 0.7), 4, 255)  # 0-3 would be taken for background
    picture[there == 0] = 0
    return np.dstack([picture.round().astype(np.uint8), there])


def write(path: Path, bands: np.ndarray, gsd: float = GSD, crs: str | None = UTM, **more) -> Path:
    place = Affine.translation(EAST, NORTH) * Affine.scale(gsd, -gsd) if crs else Affine.identity()
    with rasterio.open(path, "w", driver="GTiff", width=bands.shape[2], height=bands.shape[1], count=len(bands), dtype=bands.dtype,
                       crs=crs, transform=place, compress="deflate", **more) as dst:
        if len(bands) == 4:
            dst.colorinterp = (*dst.colorinterp[:3], ColorInterp.alpha)
        dst.write(bands)
    return path


def add(path: Path, belongs_to: str | None = None, layer: str | None = None) -> str:
    """Adds the file as the page does it with one from somebody's disk."""
    upload = training_orthophotos.begin(path.name, path.stat().st_size, belongs_to, layer)
    with path.open("rb") as file:
        training_orthophotos.add_piece(upload, 0, file)
    return training_orthophotos.finish(upload)


def orthophoto(name: str, nir: bool = True, crs: str | None = UTM) -> Source:
    """The field as an orthophoto added from somebody's disk."""
    picture = draw()
    add(write(TMP / f"{name}.tif", np.moveaxis(picture, -1, 0), crs=crs))
    if nir:
        grey = picture[::2, ::2, 1].astype(np.float32) / 255  # pixels of 4 cm
        add(write(TMP / f"{name}_NIR.tif", grey[None], GSD * 2, nodata=0), name, "NIR")
    return training_orthophotos.find(name)


def cut(source: Source, form: str = "both", **more) -> Project:
    also = tuple(layer for _, layer in source.maps if layer)
    training_service.make(source, Options(**({
        "kind": "added", "layer": "", "also": also, "area": "full", "tile_px": SIDE, "format": form} | more)))
    return Project(source.root, source.label)


def weeds_in(picture: Picture) -> list[Shape]:
    """What a person would draw on this picture: the weeds that lie in it whole."""
    out = []
    for x, y, size in WEEDS:
        points = [(a - picture.x, b - picture.y) for a, b in corners(x, y, size)]
        if all(0 <= v <= SIDE for point in points for v in point):
            out.append(Shape("weed", "polygon", tuple(points)))
    return out


def raises(kind: type[Exception], work, *args, **more) -> str:
    """What the error says that this must end with."""
    try:
        work(*args, **more)
    except kind as exc:
        return str(exc)
    raise AssertionError(f"{getattr(work, '__name__', work)} should have raised {kind.__name__}")
