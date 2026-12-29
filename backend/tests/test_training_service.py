"""Training OP (training_service, training_orthophotos): the pictures cover the
whole map or field, each lies where its table and its GeoTIFF say, empty ones
are left out by the map's own transparency (not by dark colours), JPG and TIFF
go into two folders with the same pieces, nothing is written over, orthophotos
can be added from a disk in pieces, and only admins may use it.
(Bands and vegetation indices on the RGB map's squares: test_training_bands.)

Run (from backend/):  python -m tests.test_training_service
"""

import csv
import io
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from dataclasses import replace
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-training-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from rasterio.enums import ColorInterp  # noqa: E402
from rasterio.features import geometry_mask  # noqa: E402
from rasterio.warp import transform, transform_geom  # noqa: E402
from rasterio.windows import Window  # noqa: E402

from app import auth, models  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import (  # noqa: E402
    job_runner,
    processing_service,
    queue_service,
    results_service,
    training_orthophotos,
    training_service,
    zip_stream,
)
from app.services.survey_service import flight_outline  # noqa: E402
from app.services.training_service import Options, TrainingProblem, _starts  # noqa: E402

init_db()

UTM = "EPSG:32616"
E0, N0, GSD = 627_500.0, 3_995_600.0, 0.05
W, H = 1300, 1100  # 65 x 55 m: neither side is a multiple of the picture size
rng = np.random.default_rng(1)


def write(path: Path, data: np.ndarray, turn: float = 0.0, **extra) -> Path:
    tf = rasterio.Affine.translation(E0, N0) * rasterio.Affine.rotation(turn) * rasterio.Affine.scale(GSD, -GSD)
    with rasterio.open(path, "w", driver="GTiff", width=data.shape[2], height=data.shape[1], count=data.shape[0],
                       dtype=data.dtype, crs=UTM, transform=tf, **extra) as dst:
        if len(data) == 4:
            dst.colorinterp = (*dst.colorinterp[:3], ColorInterp.alpha)
        dst.write(data)
    return path


def rgba() -> np.ndarray:
    data = rng.integers(1, 256, (4, H, W), dtype=np.uint8)
    data[:3, 300:700, 700:1200] = 3  # deep shadow: dark, but photographed
    data[3] = 255
    data[:, :, :400] = 0  # no photo there
    return data


def flight(db, name, turn=0.0):
    farm = models.Farm(name="f")
    db.add(farm)
    db.flush()
    field = models.Field(farm_id=farm.id, name="North 40")
    db.add(field)
    db.flush()
    survey = models.Survey(field_id=field.id, name=name, user_name="Tess")
    db.add(survey)
    db.flush()
    for i, (x, y) in enumerate([(12, 12), (52, 12), (52, 42), (12, 42), (30, 25)]):
        (lon,), (lat,) = transform(UTM, "EPSG:4326", [E0 + x], [N0 - y])
        db.add(models.SurveyImage(survey_id=survey.id, filename=f"{i}.JPG", file_path=f"/x/{i}.JPG", lat=lat, lon=lon))
    db.commit()
    db.refresh(survey)
    out = results_service.ensure_folder(db, survey)
    ndvi = rng.random((1, H, W), dtype=np.float32)
    ndvi[0, :, :400] = np.nan
    quick = rgba()[:3]
    for asset_type, src, path in (
        ("orthomosaic", "photogrammetry_odm", write(out / "orthomosaic_odm.tif", rgba(), turn, photometric="RGB")),
        ("ndvi", "photogrammetry_gpu", write(out / "ndvi.tif", ndvi, turn, nodata=np.nan)),
        ("orthomosaic", "direct_georeferencing", write(out / "orthomosaic_quick.tif", quick, turn, nodata=0)),
    ):
        db.add(models.SurveyAsset(survey_id=survey.id, asset_type=asset_type, source=src, format="tif", file_path=str(path)))
    db.commit()
    db.refresh(survey)
    return survey


def make_all(db, survey, options) -> list[str]:
    """The folders' names, without the flight's name they all begin with."""
    names = training_service.make(training_service.flight(db, survey), options)
    assert all(name.startswith(f"{survey.results_folder}_") for name in names)
    return [name.removeprefix(f"{survey.results_folder}_") for name in names]


def make(db, survey, options) -> str:
    (name,) = make_all(db, survey, options)  # one file type: one folder
    return name


def root(survey) -> Path:
    return results_service.outputs_dir(survey) / "Training"


def find(survey, name) -> Path:
    return training_service.find(root(survey), f"{survey.results_folder}_{name}")


def table(folder: Path) -> list[dict]:
    with (folder / "tiles.csv").open(newline="") as fh:
        return list(csv.DictReader(fh))


def test_starts():
    for length in (100, 512, 513, 1000, 1024, 1300, 5000):
        for step in (512, 384, 256):
            for edges in ("shift", "mirror"):
                starts = _starts(length, 512, step, edges)
                assert len(set(starts)) == len(starts) and starts[0] == 0
                assert starts[-1] + 512 >= length  # the end is covered
                assert all(b - a <= step for a, b in zip(starts, starts[1:]))  # and nothing between
                assert starts[-1] < length and (edges == "mirror" or length < 512 or starts[-1] + 512 == length)


def test_whole_map(db):
    """Every photographed pixel is in a picture, at the place its GeoTIFF says."""
    for turn in (0.0, 3.0):
        survey = flight(db, f"whole {turn}", turn)
        full = results_service.outputs_dir(survey) / "orthomosaic_odm.tif"
        before = full.read_bytes()
        for edges in ("shift", "mirror"):
            options = Options(area="full", tile_px=512, format="tif", edges=edges, max_empty_percent=100, overlap_percent=25)
            folder = find(survey, make(db, survey, options))
            with rasterio.open(full) as src:
                want, covered = src.read(), np.zeros((H, W), bool)
                for row in table(folder):
                    with rasterio.open(folder / "images" / row["file"]) as tile:
                        assert (tile.width, tile.height, tile.count, tile.crs) == (512, 512, 4, src.crs)
                        x, y = (round(v) for v in ~src.transform * (tile.transform.c, tile.transform.f))
                        assert (x, y) == (int(row["x"]), int(row["y"]))
                        assert tile.transform.almost_equals(src.transform * rasterio.Affine.translation(x, y), 1e-6)
                        data = tile.read()
                    w, h = min(512, W - x), min(512, H - y)
                    assert np.array_equal(data[:, :h, :w], want[:, y:y + h, x:x + w])
                    if w < 512:
                        assert edges == "mirror" and np.array_equal(data[:, :h, w], data[:, :h, w - 2])
                    covered[y:y + h, x:x + w] = True
                    e, n = src.transform * (x + 256, y + 256)
                    (lon,), (lat,) = transform(UTM, "EPSG:4326", [e], [n])
                    assert abs(float(row["centre_longitude"]) - lon) < 1e-7 and abs(float(row["centre_latitude"]) - lat) < 1e-7
                assert covered[want[3] > 0].all()
        assert full.read_bytes() == before


def test_field_and_empty(db):
    survey = flight(db, "field")
    options = Options(tile_px=256, format="jpg")
    name = make(db, survey, options)
    assert name == "RGB"
    folder = find(survey, name)
    rows = table(folder)
    with rasterio.open(results_service.outputs_dir(survey) / "orthomosaic_odm.tif") as src:
        full = src.read()
        inside = geometry_mask([transform_geom("EPSG:4326", UTM, flight_outline(survey).geometry)], (H, W), src.transform, invert=True)
    real = inside & (full[3] > 0)
    kept = {}
    for row in rows:
        x, y = int(row["x"]), int(row["y"])
        part = real[y:y + 256, x:x + 256]
        assert abs(part.mean() * 100 - float(row["filled_percent"])) < 0.2 and part.mean() >= 0.3
        kept[x, y] = True
        picture = Image.open(folder / "images" / row["file"])
        assert picture.size == (256, 256) and picture.mode == "RGB"
        pixels = np.asarray(picture).astype(int)
        if not part.all():
            assert pixels[~part].mean() < 12  # black outside the line (a JPG blurs its edge a little)
    # what was left out really is too empty; the deep shadow is not
    with rasterio.open(results_service.outputs_dir(survey) / "orthomosaic_odm.tif") as src:
        line = training_service.crop_service.pixel_outline(src, flight_outline(survey).geometry)
        for t in training_service._grid(src, line, options):
            assert ((t.x, t.y) in kept) == (real[t.y:t.y + 256, t.x:t.x + 256].mean() >= 0.3)
    assert any(real[y:y + 256, x:x + 256].all() and full[:3, y:y + 256, x:x + 256].max() < 10 or
               (full[0, y:y + 256, x:x + 256] == 3).mean() > 0.75 for x, y in kept)

    source = training_service.flight(db, survey)
    guess = training_service.estimate(source, *training_service.check(source, options), options)
    info = json.loads((folder / "dataset.json").read_text())
    assert guess["images"] + guess["left_out"] == info["images"] + info["left_out"] == guess["rows"] * guess["columns"]
    assert abs(guess["images"] - info["images"]) <= 1
    assert all(row["file"] == f"{survey.results_folder}_r{int(row['row']):03d}_c{int(row['column']):03d}.jpg" for row in rows)

    # 0: only full pictures; the quick map has no transparency but a "no data" value
    for kind, called in (("detailed", "PNG_2"), ("quick", "Quick_PNG")):  # 2: RGB holds other pieces
        full_only = make(db, survey, replace(options, kind=kind, max_empty_percent=0, format="png"))
        assert full_only == called
        assert {row["filled_percent"] for row in table(find(survey, full_only))} == {"100.0"}


def test_jpg_and_tiff(db):
    """One run, two folders: the same pieces under the same names."""
    survey = flight(db, "both", 3.0)
    options = Options(tile_px=256)
    assert options.format == "both"
    source = training_service.flight(db, survey)
    said = training_service.estimate(source, *training_service.check(source, options), options)["folders"]
    assert make_all(db, survey, options) == ["RGB", "TIF"] and said == [f"{survey.results_folder}_{e}" for e in ("RGB", "TIF")]
    jpg, tif = find(survey, "RGB"), find(survey, "TIF")
    rows = table(jpg)
    assert len(rows) > 5 and [{**r, "file": r["file"].replace(".jpg", ".tif")} for r in rows] == table(tif)
    for folder, form in ((jpg, "jpg"), (tif, "tif")):
        info = json.loads((folder / "dataset.json").read_text())
        files = sorted(p.name for p in (folder / "images").iterdir())
        assert files == sorted(r["file"] for r in table(folder)) and {f[-4:] for f in files} == {f".{form}"}
        assert info["name"] == folder.name and info["options"]["format"] == form and info["images"] == len(files)
        assert info["size_bytes"] == sum(p.stat().st_size for p in (folder / "images").iterdir())
    with rasterio.open(results_service.outputs_dir(survey) / "orthomosaic_odm.tif") as src:
        for row in rows:
            with rasterio.open(tif / "images" / row["file"].replace(".jpg", ".tif")) as tile:
                colours, there = tile.read([1, 2, 3]).astype(int), tile.read(4) > 0
                assert tile.transform.almost_equals(src.transform * rasterio.Affine.translation(int(row["x"]), int(row["y"])), 1e-6)
            picture = np.moveaxis(np.asarray(Image.open(jpg / "images" / row["file"])).astype(int), -1, 0)
            assert np.abs(picture - colours)[:, there].mean() < 6  # the same place (noise is the hardest there is for a JPG)
    # each has its own ZIP, named and packed like the folder
    assert {name.split("/")[0] for name, _ in training_service.archive_files([tif])} == {tif.name}
    assert [s["name"] for s in training_service.sets(root(survey))] == said
    assert training_service.together(root(survey), tif.name) == (survey.results_folder, [jpg, tif])


def test_numbers(db):
    """Folders with the same number hold the same pieces, whenever they were made."""
    survey = flight(db, "numbers")
    options = Options(tile_px=256, format="jpg")
    assert make(db, survey, options) == "RGB"
    assert make(db, survey, replace(options, format="tif")) == "TIF"  # made later, with the same settings
    stems = [{r["file"][:-4] for r in table(find(survey, name))} for name in ("RGB", "TIF")]
    assert stems[0] == stems[1]
    assert make(db, survey, replace(options, format="tif", tile_px=512)) == "TIF_2"  # other pieces
    assert make(db, survey, options) == "RGB_3"  # RGB is there, and TIF_2 holds other pieces than these
    assert make_all(db, survey, replace(options, format="both", tile_px=512)) == ["RGB_4", "TIF_4"]
    four = {r["file"] for r in table(find(survey, "RGB_4"))}
    assert all(f.startswith(f"{survey.results_folder}_4_r") for f in four)  # no two pictures of a flight have one name
    names = [r["file"] for s in training_service.sets(root(survey)) for r in table(root(survey) / s["name"])]
    assert len(names) == len(set(names))
    # other layers and maps say so in their names; NDVI joins the RGB pictures with its settings
    assert make(db, survey, Options(layer="NDVI", format="tif", tile_px=512)) == "NDVI_TIF_2"
    assert make_all(db, survey, Options(kind="quick", tile_px=512)) == ["Quick_RGB", "Quick_TIF"]
    # a map made again is another map, also with the same settings
    full = results_service.outputs_dir(survey) / "orthomosaic_odm.tif"
    os.utime(full, (time.time() + 100, time.time() + 100))
    assert make(db, survey, replace(options, format="png")) == "PNG_5"


def test_white_background(db):
    """An imported map with neither transparency nor a "no data" value."""
    data = rng.integers(20, 200, (3, 600, 600), dtype=np.uint8)
    data[:, :, :300] = 255
    data[:, :200] = 0
    data[:, 400:420, 400:420] = 255  # a white ground target in the field
    data[:, 0:9, 0:9] = 1  # JPEG blurs a background a little
    with rasterio.open(write(_TMP / "white.tif", data)) as src:
        seen, sure = training_service.where_seen(src, src.read())
        assert not sure and not seen[:200].any() and not seen[:, :300].any() and seen[200:, 300:].sum() == 400 * 300 - 400
        got, there = training_service._read(src, training_service.Tile(0, 0, 300, 200, 256, 256), None, Options(tile_px=256))
        assert (got[:, 200:220, 100:120] == 255).all() and there.mean() > 0.99  # it stays white
    # a mask inside the file, as with JPEG compression
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(
            _TMP / "mask.tif", "w", driver="GTiff", width=600, height=600, count=3, dtype="uint8", compress="jpeg",
            photometric="YCBCR", tiled=True) as dst:
        dst.write(data)
        dst.write_mask(np.broadcast_to(np.arange(600) >= 300, (600, 600)))
    with rasterio.open(_TMP / "mask.tif") as src:
        seen, sure = training_service.where_seen(src, src.read())
        assert sure and seen[:, 300:].all() and not seen[:, :300].any()
        got, there = training_service._read(src, training_service.Tile(0, 0, 200, 0, 256, 256), None, Options(tile_px=256))
        assert not got[:, :, :100].any() and abs(there.mean() - 156 / 256) < 1e-9


def test_small_map_and_limits(db):
    survey = flight(db, "small")
    options = Options(area="full", tile_px=2048, max_empty_percent=100, format="tif")
    for edges in ("shift", "mirror"):
        folder = find(survey, make(db, survey, replace(options, edges=edges)))
        (row,) = table(folder)
        with rasterio.open(folder / "images" / row["file"]) as tile:
            assert tile.shape == (2048, 2048)
            assert (tile.read(4)[H:].max() == 0) == (edges == "shift")
    for bad in (Options(layer="DSM", format="tif"), Options(also=("NIR",)), Options(max_empty_percent=0, tile_px=2048)):
        try:
            make(db, survey, bad)
            raise AssertionError(f"{bad} was made")
        except TrainingProblem:
            pass
    assert not list(root(survey).glob("*.part"))
    # an index keeps its values and its "no data"
    folder = find(survey, make(db, survey, Options(layer="NDVI", format="tif", tile_px=512)))
    row = table(folder)[0]
    with rasterio.open(folder / "images" / row["file"]) as tile, \
            rasterio.open(results_service.outputs_dir(survey) / "ndvi.tif") as src:
        got = tile.read(1)
        want = src.read(1, window=Window(int(row["x"]), int(row["y"]), 512, 512))
        assert np.isnan(tile.nodata) and np.isfinite(got).any() and np.array_equal(got[np.isfinite(got)], want[np.isfinite(got)])


def test_kept_labels(db):
    survey = flight(db, "labels")
    options = Options(tile_px=512, format="jpg")
    first = find(survey, make(db, survey, options))
    label = first / "images" / table(first)[0]["file"].replace(".jpg", ".txt")
    label.write_text("0 0.5 0.5 0.1 0.1")
    assert make(db, survey, options) == "RGB_2"  # not over the first
    assert label.exists() and [s["name"][-5:] for s in training_service.sets(root(survey))] in (["RGB_2", "s_RGB"], ["s_RGB", "RGB_2"])
    assert training_service.delete(first) == 1 and label.exists() and not list(first.rglob("*.jpg"))
    second = find(survey, "RGB_2")
    assert training_service.delete(second) == 0 and not second.exists()
    # the first folder still has the label: nothing new goes into it, or beside it under its number
    assert training_service.sets(root(survey)) == [] and make_all(db, survey, replace(options, format="both")) == ["RGB_2", "TIF_2"]


def test_zip_of_many_files():
    """More files than a program may have open."""
    import resource

    here = _TMP / "many"
    here.mkdir()
    files = []
    for i in range(300):
        (here / f"{i}.txt").write_text(str(i) * i)
        files.append((f"set/{i}.txt", here / f"{i}.txt"))
    limits = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (120, limits[1]))
    try:
        archive = zip_stream.ZipStream(files, hold_open=False)
        content = b"".join(archive)
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, limits)
    assert len(content) == archive.size
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        assert z.testzip() is None and z.read("set/299.txt").decode() == "299" * 299
    # and more than the short count in a ZIP can say
    archive = zip_stream.ZipStream([(f"{i}.txt", here / "3.txt") for i in range(66_000)], hold_open=False)
    content = b"".join(archive)
    assert len(content) == archive.size
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        assert len(z.namelist()) == 66_000 and z.read("65999.txt") == b"333"


def test_api(db):
    survey = flight(db, "api")
    at = f"flights/{survey.id}"
    tokens = {}
    for name, role in (("ada", "admin"), ("sam", "operator"), ("ann", "farmer")):
        user = models.User(email=f"{name}@x.org", password_hash=auth.hash_password("password-1"), role=role)
        db.add(user)
        db.flush()
        tokens[name] = auth.create_session(db, user)
    db.commit()
    client = TestClient(app)  # without "with": the API's startup checks Docker

    def call(method, path, who="ada", **kw):
        return client.request(method, f"/api/training/{path}", headers={"Authorization": f"Bearer {tokens[who]}"}, **kw)

    for who in ("sam", "ann"):
        assert {call("GET", "flights", who).status_code, call("GET", at, who).status_code,
                call("POST", f"{at}/sets", who, json={}).status_code} == {403}
    assert client.get("/api/training/flights").status_code == 401
    assert survey.id in [f["id"] for f in call("GET", "flights").json()]
    about = call("GET", at).json()
    assert about["line"]["made_from"] == "photos" and about["area"] == "field" and about["sets"] == []
    assert [(m["kind"], m["layer"], m["picture"]) for m in about["maps"]] == [
        ("detailed", "RGB", True), ("detailed", "NDVI", False), ("quick", "RGB", True)]
    assert abs(about["maps"][0]["gsd_cm"] - 5) < 1e-6
    guess = call("POST", f"{at}/estimate", json={"tile_px": 256}).json()
    assert guess["images"] > 0 and guess["folders"] == [f"{survey.results_folder}_RGB", f"{survey.results_folder}_TIF"]
    for bad in ({"tile_px": 100}, {"overlap_percent": 90}, {"also": ["NIR"]}, {"layer": "../x"}, {"format": "gif"}):
        assert call("POST", f"{at}/estimate", json=bad).status_code == 422
        assert call("POST", f"{at}/sets", json=bad).status_code == 422

    queued = []
    real, job_runner.submit = job_runner.submit, lambda job_id, pipeline, queue="quick": queued.append((job_id, pipeline, queue))
    try:
        assert call("POST", f"{at}/sets", json={"tile_px": 256}).status_code == 202
        assert call("POST", f"{at}/sets", json={"tile_px": 256}).status_code == 409
    finally:
        job_runner.submit = real
    (job_id, pipeline, queue), = queued
    assert queue == "quick"
    job_runner._run(job_id, pipeline)
    db.expire_all()
    job = db.get(models.ProcessingJob, job_id)
    assert job.status == "COMPLETED" and queue_service.kind(job) == "training"

    made, tiff = call("GET", at).json()["sets"]
    assert [made["name"], tiff["name"]] == guess["folders"] and made["images"] == tiff["images"]
    assert (made["options"]["format"], tiff["options"]["format"]) == ("jpg", "tif")
    assert call("POST", f"{at}/estimate", json={"tile_px": 256}).json()["folders"][0].endswith("_RGB_2")
    assert made["group"] == tiff["group"] == survey.results_folder and made["rows"] * made["columns"] == made["images"] + made["left_out"]
    small = call("GET", f"{at}/sets/{tiff['name']}/images/{tiff['samples'][0]}?small=true")
    assert Image.open(io.BytesIO(small.content)).format == "WEBP"
    assert call("DELETE", f"{at}/sets/{tiff['name']}").json()["files_left"] == 0
    base = f"{at}/sets/{made['name']}"
    picture = call("GET", f"{base}/images/{made['samples'][0]}")
    assert picture.status_code == 200 and Image.open(io.BytesIO(picture.content)).size == (256, 256)
    small = call("GET", f"{base}/images/{made['samples'][0]}?small=true")
    assert small.headers["content-type"] == "image/webp" and Image.open(io.BytesIO(small.content)).format == "WEBP"
    for path in (f"{base}/images/tiles.csv", f"{base}/images/..%2Ftiles.csv", f"{at}/sets/..%2F..", f"{at}/sets/x/download"):
        assert call("GET", path).status_code == 404
    archive = call("GET", f"{base}/download")
    assert int(archive.headers["content-length"]) == len(archive.content)
    assert archive.headers["content-disposition"].endswith(f"''{made['name']}.zip")
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert z.testzip() is None and len(z.namelist()) == made["images"] + 2
    assert {call(m, p, "sam").status_code for m, p in (("GET", f"{base}/download"), ("DELETE", base))} == {403}
    assert call("DELETE", base).json() == {"deleted": made["name"], "files_left": 0}
    assert call("GET", at).json()["sets"] == []

    # thumbnails of measured layers are drawn in the app's colours
    (name,) = training_service.make(training_service.flight(db, survey), Options(layer="NDVI", format="tif", tile_px=512))
    file = table(root(survey) / name)[0]["file"]
    assert Image.open(io.BytesIO(call("GET", f"{at}/sets/{name}/images/{file}?small=true").content)).format == "WEBP"

    # a run that can't make anything says why
    job = processing_service.create_job(db, survey, processing_service.TRAINING_STEPS)
    db.commit()
    job_runner._run(job.id, lambda d, j: processing_service.run_training_job(d, j, Options(tile_px=4096, max_empty_percent=0)))
    db.expire_all()
    assert db.get(models.ProcessingJob, job.id).status == "FAILED"
    assert "full enough" in db.get(models.ProcessingJob, job.id).error_message
    db.add(models.SurveyAsset(survey_id=survey.id, asset_type="orthomosaic", source="manual_import", format="tif",
                              file_path=str(results_service.outputs_dir(survey) / "orthomosaic_odm.tif")))
    db.commit()
    assert ("imported", "RGB") in [(m["kind"], m["layer"]) for m in call("GET", at).json()["maps"]]
    check_disk(call)


def check_disk(call):
    """An orthophoto from somebody's disk: added in pieces, cut, deleted."""
    assert {call(m, p, who, **kw).status_code for who in ("sam", "ann") for m, p, kw in (
        ("GET", "orthophotos", {}), ("POST", "uploads", {"json": {"filename": "a.tif", "size_bytes": 5}}),
        ("DELETE", "orthophotos/x", {}))} == {403}

    def add(filename, content, piece=300_000):
        res = call("POST", "uploads", json={"filename": filename, "size_bytes": len(content)})
        if res.status_code != 201:
            return res
        up = f"uploads/{res.json()['upload_id']}"
        done = 0
        while done < len(content):
            res = call("POST", f"{up}?offset={done}", files={"file": content[done:done + piece]})
            assert res.status_code == 200 and res.json()["received"] == min(len(content), done + piece)
            again = call("POST", f"{up}?offset={done}", files={"file": content[done:done + piece]})  # the answer got lost
            assert again.json()["received"] == res.json()["received"]
            done = res.json()["received"]
        return call("POST", f"{up}/finish")

    tif = write(_TMP / "0523 (100ft).tif", rgba(), photometric="RGB")
    content = tif.read_bytes()
    made = add("C:\\maps\\0523 (100ft).tif", content)
    assert made.status_code == 201 and made.json()["id"] == "0523-100ft" and made.json()["size_bytes"] == len(content)
    folder = training_orthophotos.settings.training_dir / "0523-100ft"
    assert (folder / "0523-100ft.tif").read_bytes() == content
    assert add("0523 (100ft).TIFF", content).json()["id"] == "0523-100ft_2"  # not over the first
    assert not list((training_orthophotos.settings.training_dir / ".uploads").iterdir())

    # what can't be used is refused, and nothing of it stays
    vrt = b'<VRTDataset rasterXSize="9" rasterYSize="9"><VRTRasterBand dataType="Byte" band="1"/></VRTDataset>'
    with rasterio.open(_TMP / "palette.tif", "w", driver="GTiff", width=300, height=300, count=1, dtype="uint8") as dst:
        dst.write_colormap(1, {0: (0, 0, 0), 1: (9, 9, 9)})
        dst.write(np.ones((1, 300, 300), np.uint8))
    for name, data in (("a.jpg", b"x"), ("a.tif", b"not a picture"), ("a.tif", vrt), ("a.tif", content[: len(content) // 2]),
                       ("a.tif", (_TMP / "palette.tif").read_bytes())):
        res = add(name, data)
        assert res.status_code == 422 and "TIFF" in res.json()["detail"], (name, res.text)
    assert call("POST", "uploads", json={"filename": "a.tif", "size_bytes": 10**15}).status_code == 422  # no room
    up = call("POST", "uploads", json={"filename": "a.tif", "size_bytes": 5}).json()["upload_id"]
    assert call("POST", f"uploads/{up}/finish").status_code == 422  # not complete
    assert call("POST", f"uploads/{up}?offset=0", files={"file": b"123456"}).status_code == 422  # more than was said
    assert call("POST", f"uploads/{up}?offset=0", files={"file": b"1"}).status_code == 404
    assert call("DELETE", f"uploads/{up}").status_code == 204 and call("DELETE", "uploads/..").status_code in (404, 405)
    assert not list((training_orthophotos.settings.training_dir / ".uploads").iterdir())
    assert sorted(o["id"] for o in call("GET", "orthophotos").json()) == ["0523-100ft", "0523-100ft_2"]

    at = "orthophotos/0523-100ft"
    about = call("GET", at).json()
    assert about["line"] is None and about["area"] == "full" and [(m["kind"], m["layer"], m["picture"]) for m in about["maps"]] == [("added", "", True)]
    assert call("GET", f"{at}/job").json() is None and call("GET", "orthophotos/..%2Fresults").status_code == 404
    options = {"kind": "added", "layer": "", "area": "full", "tile_px": 256}
    assert call("POST", f"{at}/sets", json={**options, "area": "field"}).status_code == 422  # no line
    guess = call("POST", f"{at}/estimate", json=options).json()

    def cut(at, options):
        assert call("POST", f"{at}/sets", json=options).status_code == 202
        for _ in range(300):
            job = call("GET", f"{at}/job").json()
            if job["finished_at"] and job["status"] in ("COMPLETED", "FAILED"):
                return job
            time.sleep(0.1)
        raise AssertionError("not finished")

    job = cut(at, options)
    assert job["status"] == "COMPLETED" and job["progress"]["percent"] == 100 and job["steps"][0]["status"] == "complete"
    made, tiff = call("GET", at).json()["sets"]
    assert [made["name"], tiff["name"]] == guess["folders"] == ["0523-100ft_RGB", "0523-100ft_TIF"]
    assert abs(made["images"] - guess["images"]) <= 1 and made["images"] == tiff["images"]
    assert made["samples"][0].startswith("0523-100ft_r001_c") and tiff["samples"][0][:-4] == made["samples"][0][:-4]
    info = json.loads((folder / "0523-100ft_TIF" / "dataset.json").read_text())
    assert info["orthophoto"] == "0523-100ft.tif" and info["crs"] == UTM
    with zipfile.ZipFile(io.BytesIO(call("GET", f"{at}/sets/0523-100ft_TIF/download").content)) as z:
        assert z.testzip() is None and "0523-100ft_TIF/tiles.csv" in z.namelist()
    failed = cut(at, {**options, "tile_px": 4096, "max_empty_percent": 0})
    assert failed["status"] == "FAILED" and "full enough" in failed["error_message"] and failed["steps"][0]["status"] == "failed"

    # neither coordinates nor colours: only a grey picture
    with rasterio.open(_TMP / "grey.tif", "w", driver="GTiff", width=700, height=700, count=1, dtype="uint8") as dst:
        dst.write(rng.integers(20, 200, (1, 700, 700), dtype=np.uint8))
    assert add("grey.tif", (_TMP / "grey.tif").read_bytes()).status_code == 201
    assert cut("orthophotos/grey", options)["status"] == "COMPLETED"
    grey = call("GET", "orthophotos/grey").json()
    assert grey["maps"][0]["gsd_cm"] is None and [s["images"] for s in grey["sets"]] == [9, 9]
    rows = table(training_orthophotos.settings.training_dir / "grey" / "grey_JPG")
    assert rows[0]["centre_longitude"] == "" and rows[-1]["x"] == "444"
    for made in grey["sets"]:
        res = call("GET", f"orthophotos/grey/sets/{made['name']}/images/{made['samples'][0]}?small=true")
        assert Image.open(io.BytesIO(res.content)).format == "WEBP"

    (folder / "0523-100ft_RGB" / "images" / "labels.json").write_text("{}")
    assert call("DELETE", at).json() == {"deleted": "0523-100ft", "files_left": 1}
    assert (folder / "0523-100ft_RGB" / "images" / "labels.json").exists() and not list(folder.rglob("*.jpg"))
    assert not list(folder.rglob("*.tif"))
    assert call("DELETE", "orthophotos/grey").json()["files_left"] == 0
    assert [o["id"] for o in call("GET", "orthophotos").json()] == ["0523-100ft_2"] and tif.read_bytes() == content


def main():
    db = SessionLocal()
    try:
        test_starts()
        test_whole_map(db)
        test_field_and_empty(db)
        test_jpg_and_tiff(db)
        test_numbers(db)
        test_white_background(db)
        test_small_map_and_limits(db)
        test_kept_labels(db)
        test_zip_of_many_files()
        test_api(db)
    finally:
        db.close()
    shutil.rmtree(_TMP, ignore_errors=True)  # 200 MB; stays when a check fails, to be looked at
    print("training images: all checks passed")


if __name__ == "__main__":
    main()
