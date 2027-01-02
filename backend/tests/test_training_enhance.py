"""Training OP's larger pictures and their map (training_enhance, training_map),
with the way that needs no AI model ("bicubic"):
- every picture is there, under its name, on its ground, and the orthophoto and
  the pictures that were there are only read
- put together they are the same as the whole orthophoto made larger in one go:
  no line where two pictures meet, nothing off its place
- an empty part of the field stays empty
- only photos are enhanced, never a band or an index
- a job that is stopped leaves nothing behind
- the tiles for the page and for the field's map show the right ground

Run (from backend/):  python -m tests.test_training_enhance
"""

import hashlib
import io
import math
from pathlib import Path

from tests.training_field import EAST, GSD, HIGH, NORTH, SIDE, UTM, WEEDS, WIDTH, cut, draw, orthophoto, raises  # first

import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from PIL import Image  # noqa: E402
from rasterio.warp import transform  # noqa: E402

from app.services import (  # noqa: E402
    training_enhance,
    training_jobs,
    training_map,
    training_service,
    training_upscale,
)
from app.services.training_labels import Project  # noqa: E402
from app.services.training_service import Options, TrainingProblem  # noqa: E402


def sums(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def off(a: np.ndarray, b: np.ndarray, where: np.ndarray) -> float:
    """By how much two pictures differ there, as the mean of their colours (0-255)."""
    return float(np.abs(a.astype(int) - b.astype(int)).mean(axis=2)[where].mean())


def opened(data: bytes | Path, mode: str = "RGB") -> np.ndarray:
    with Image.open(io.BytesIO(data) if isinstance(data, bytes) else data) as picture:
        return np.asarray(picture.convert(mode))  # a tile that is seen everywhere comes without transparency


def test_make(source, project) -> Project:
    whole = draw()
    before = sums(source.root)
    done = training_enhance.make(source.root, project.group, "bicubic", 2)
    assert done == {"name": "North_RGB_Bicubic_x2", "images": len(project.pictures)}
    assert {k: v for k, v in sums(source.root).items() if not k.startswith(done["name"])} == before
    folder = source.root / done["name"]
    about = training_service._info(folder)
    assert about["enhanced"] == {"method": "bicubic", "scale": 2, "from": "North_TIF"} and about["gsd_cm"] == 1

    # the larger map is the orthophoto, enlarged
    large = training_upscale.enlarge_plainly(whole[..., :3], 2)
    there = np.kron(whole[..., 3] > 0, np.ones((2, 2), bool))
    inside = there.copy()
    for axis in (0, 1):
        for step in (-4, 4):
            inside &= np.roll(there, step, axis)
    with rasterio.open(folder / "stitched.tif") as src:
        assert (src.width, src.height, src.crs.to_string()) == (WIDTH * 2, HIGH * 2, UTM)
        assert src.transform.almost_equals(rasterio.Affine(GSD / 2, 0, EAST, 0, -GSD / 2, NORTH)) and src.overviews(1)
        picture, seen = np.moveaxis(src.read(), 0, -1), src.dataset_mask() > 0
    assert (seen != there).mean() < 0.001 and off(picture, large, inside) < 2.5  # the JPEG compression
    columns = sorted({p.x for p in project.pictures} | {p.x + SIDE for p in project.pictures})
    edges = np.zeros_like(inside)
    for x in (c for c in columns if 0 < c < WIDTH):
        edges[:, x * 2 - 2:x * 2 + 2] = True
    assert off(picture, large, inside & edges) < 1.2 * off(picture, large, inside & ~edges)  # no line where pictures meet

    table = {row["file"]: row for row in training_enhance.Pictures(folder).rows}
    assert len(table) == len(project.pictures)
    for p in project.pictures[::5]:
        row = table[f"{p.name}.jpg"]
        assert (int(row["x"]), int(row["y"])) == (p.x * 2, p.y * 2)
        mine, here = opened(folder / "images" / f"{p.name}.jpg"), np.s_[p.y * 2:(p.y + SIDE) * 2, p.x * 2:(p.x + SIDE) * 2]
        assert mine.shape == (SIDE * 2, SIDE * 2, 3) and off(mine, large[here], inside[here]) < 2
        assert not mine[~there[here]].max(initial=0) > 24  # empty stays empty

    shown = next(s for s in training_service.sets(source.root) if s["name"] == done["name"])
    assert shown["stitched"]["width"] == WIDTH * 2 and shown["enhanced"]["method"] == "bicubic" and shown["images"] == len(table)
    assert "already" in raises(TrainingProblem, training_enhance.check, source.root, project.group, "bicubic", 2)
    assert "no such way" in raises(TrainingProblem, training_enhance.check, source.root, project.group, "waifu", 2)
    assert "AI models" in raises(TrainingProblem, training_enhance.check, source.root, project.group, "localsr", 2)
    return Project(source.root, project.group)


def test_compare(source, project):
    """What is shown before is what is made."""
    photos = training_enhance.photos(source.root, project.group)
    assert photos.name == "North_TIF"  # nothing was lost in these
    large, p = training_upscale.enlarge_plainly(draw()[..., :3], 2), project.pictures[2]
    for x, y in ((0, 0), (64, 100), (900, 900)):  # the last one lies outside: it is moved into the picture
        part = opened(training_enhance.compare(photos, p.name, "bicubic", 2, x, y, 128))
        a, b = (p.x + min(x, SIDE - 128)) * 2, (p.y + min(y, SIDE - 128)) * 2
        assert part.shape == (256, 256, 3) and off(part, large[b:b + 256, a:a + 256], np.ones((256, 256), bool)) < 3
    raises(TrainingProblem, training_enhance.compare, photos, "x", "bicubic", 2, 0, 0, 128)
    real, training_jobs.flight_on_gpu = training_jobs.flight_on_gpu, lambda: "the field map of flight A needs the graphics card"
    try:  # what needs the card waits, the others go on without it
        assert "has to wait: the field map of flight A" in raises(
            TrainingProblem, training_enhance.compare, photos, p.name, "realesrgan", 2, 0, 0, 128)
        assert opened(training_enhance.compare(photos, p.name, "bicubic", 2, 0, 0, 128)).shape == (256, 256, 3)
    finally:
        training_jobs.flight_on_gpu = real


def test_only_photos():
    """A band on its own can't be enhanced: it holds measurements."""
    source = orthophoto("Bands")
    for made in training_service.make(source, Options(kind="added", layer="NIR", area="full", tile_px=SIDE, format="both")):
        assert "NIR" in made
    assert training_enhance.photos(source.root, "Bands") is None
    assert "Only colour photos" in raises(TrainingProblem, training_enhance.check, source.root, "Bands", "bicubic", 2)


def test_stopped(source, project):
    """Stopped in the middle, and one that was cut off by a restart: nothing of either stays."""
    left = source.root / f"old{training_enhance.MAKING}"
    (left / "images").mkdir(parents=True)
    count = []

    def stop_soon(done, total, unit="", said=None):
        count.append(done)
        if done == 7:
            raise training_jobs.Stopped

    real, training_jobs.report = training_jobs.report, stop_soon
    before = sums(source.root)
    try:
        raises(training_jobs.Stopped, training_enhance.make, source.root, project.group, "bicubic", 4)
    finally:
        training_jobs.report = real
    assert count[-1] == 7 and sums(source.root) == before
    assert not [p for p in source.root.iterdir() if p.name.endswith(training_enhance.MAKING)]


def test_map(source, project):
    whole = draw()
    first, second = training_map.maps(source, project.group)
    assert (first["id"], first["width"], first["height"], first["scale"]) == ("orthophoto", WIDTH, HIGH, 1)
    assert (second["id"], second["width"], second["height"], second["scale"], second["left"], second["top"]) == (
        "North_RGB_Bicubic_x2", WIDTH, HIGH, 2, 0, 0)

    def tile(m, *at):
        return opened(training_map.tile(m["path"], *at, m["scale"], m["left"], m["top"]), "RGBA")

    # each pixel of the orthophoto, and the same ground from the larger map
    part = tile(first, 0, 1, 0)
    assert part.shape == (512, 512, 4) and off(part[..., :3], whole[:512, 512:1024, :3], np.ones((512, 512), bool)) < 4
    same = tile(second, 0, 1, 0)
    assert off(same[..., :3], part[..., :3], np.ones((512, 512), bool)) < 8
    near = tile(second, -1, 2, 0)  # its own pixels: 256 of the orthophoto's to a side
    assert off(near[..., :3], training_upscale.enlarge_plainly(whole[:256, 512:768, :3], 2), np.ones((512, 512), bool)) < 5
    for m in (first, second):
        corner = tile(m, 0, 2, 2)  # half of it is off the map, the rest empty
        assert corner[..., 3].max() == 0
        small = tile(m, 3, 0, 0)  # the whole field
        assert (small[:HIGH // 8, :WIDTH // 8, 3] > 0).mean() > 0.85 and small[HIGH // 8 + 1:, :, 3].max() == 0
        x, y, _ = WEEDS[8]
        b = tile(m, 1, x // 1024, y // 1024)
        r, g, blue, _ = b[(y % 1024) // 2, (x % 1024) // 2]
        assert r < 70 and g < 120 and g > r + 25  # the weed is where it was
    assert tile(first, 0, -1, 0)[..., 3].max() == 0

    # on the globe
    meta = training_map.web_meta(second["path"])
    right, bottom = EAST + WIDTH * GSD, NORTH - HIGH * GSD  # its four corners: the map is a little turned against north
    lon, lat = transform(UTM, "EPSG:4326", [EAST, right, EAST, right], [NORTH, NORTH, bottom, bottom])
    assert all(abs(a - b) < 5e-8 for a, b in zip(meta["bounds"], (min(lon), min(lat), max(lon), max(lat))))
    assert abs(meta["source_gsd_m"] - GSD / 2) < 1e-4 and meta["maxzoom"] >= 23
    for x, y, _ in WEEDS[:6]:
        (lon,), (lat,) = transform(UTM, "EPSG:4326", [EAST + x * GSD], [NORTH - y * GSD])
        for zoom in (22, meta["maxzoom"]):
            n = 2**zoom
            column, row = (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
            picture = opened(training_map.web_tile(second["path"], zoom, int(column), int(row)), "RGBA")
            r, g, _, seen = picture[int(row % 1 * picture.shape[0]), int(column % 1 * picture.shape[1])]
            assert seen == 255 and r < 75 and g < 125 and g > r + 20, (x, y, zoom, r, g)


def test_without_coordinates():
    source = orthophoto("Flat", nir=False, crs=None)
    project = cut(source, "jpg")
    training_enhance.make(source.root, project.group, "bicubic", 2)
    _, large = training_map.maps(source, project.group)
    assert opened(training_map.tile(large["path"], 0, 0, 0, 2)).shape == (512, 512, 3)
    raises((ValueError, AttributeError), training_map.web_meta, large["path"])


def test_deleted(source, project):
    """The enhanced pictures go alone, or stay when the others are deleted."""
    before = sums(source.root)
    training_enhance.make(source.root, project.group, "bicubic", 4)
    assert training_service.delete(source.root / "North_RGB_Bicubic_x4") == 0 and sums(source.root) == before
    for folder, info in project.sets:
        if not info.get("enhanced"):
            training_service.delete(folder)
    (left,) = training_service.sets(source.root)
    assert left["enhanced"] and training_map.stitched(source.root / left["name"])


def main():
    source = orthophoto("North")
    project = test_make(source, cut(source))
    test_compare(source, project)
    test_only_photos()
    test_stopped(source, project)
    test_map(source, project)
    test_without_coordinates()
    test_deleted(source, project)
    print("training enhance: all checks passed")


if __name__ == "__main__":
    main()
