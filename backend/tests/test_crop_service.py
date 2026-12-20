"""Copies of a flight's maps cut along the field outline (crop_service): the
pixels inside are the full map's own, outside there is nothing, the full maps
and the field map's assets stay as they were, the outline is the flight's own,
and a problem with the copies never costs the map. Their preview pictures, and
the ZIP of them all (zip_stream).

Run (from backend/):  python -m tests.test_crop_service
"""

import io
import json
import os
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-crop-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from rasterio.features import geometry_mask  # noqa: E402
from rasterio.warp import transform, transform_geom  # noqa: E402
from rasterio.windows import Window  # noqa: E402
from shapely.geometry import Point, shape  # noqa: E402

from app import auth, models  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import (  # noqa: E402
    boundary_file_service,
    crop_service,
    gcp_file_service,
    job_runner,
    processing_service,
    results_service,
    zip_stream,
)
from app.services.survey_service import (  # noqa: E402
    delete_survey_files,
    flight_outline,
    update_field_boundary_from_images,
)

init_db()

UTM = "EPSG:32616"
E0, N0 = 627_500.0, 3_995_600.0  # the map's top left corner, near the Ditty Road field
SIZE_M = 60.0
rng = np.random.default_rng(1)


def lonlat(e, n):
    (lon,), (lat,) = transform(UTM, "EPSG:4326", [e], [n])
    return lon, lat


def write(path: Path, data: np.ndarray, gsd: float, nodata, turn: float = 0.0, **extra) -> Path:
    tf = rasterio.Affine.translation(E0, N0) * rasterio.Affine.rotation(turn) * rasterio.Affine.scale(gsd, -gsd)
    with rasterio.open(path, "w", driver="GTiff", height=data.shape[1], width=data.shape[2], count=data.shape[0],
                       dtype=data.dtype, crs=UTM, transform=tf, nodata=nodata, **extra) as dst:
        dst.write(data)
    return path


def colours(count: int, gsd: float = 0.05) -> np.ndarray:
    n = round(SIZE_M / gsd)
    data = rng.integers(1, 256, (count, n, n), dtype=np.uint8)
    data[:, :, : n // 3] = 0  # no photo there
    if count == 4:
        data[3] = np.where(data[0] > 0, 255, 0)
    return data


def flight(db, name="100ft", field=None, inset=15.0, owner=None):
    """A flight whose photos make a square outline, `inset` metres inside the map."""
    if field is None:
        farm = models.Farm(name="f", owner_id=owner.id if owner else None)
        db.add(farm)
        db.flush()
        field = models.Field(farm_id=farm.id, name="North 40")
        db.add(field)
        db.flush()
    survey = models.Survey(field_id=field.id, name=name, user_name="Crop")
    db.add(survey)
    db.flush()
    a, b = inset, SIZE_M - inset
    for i, (x, y) in enumerate([(a, a), (b, a), (b, b), (a, b), (30, 30)]):
        lon, lat = lonlat(E0 + x, N0 - y)
        db.add(models.SurveyImage(survey_id=survey.id, filename=f"{i}.JPG", file_path=f"/x/{i}.JPG", lat=lat, lon=lon))
    db.commit()
    db.refresh(survey)
    return survey


def give_maps(db, survey) -> Path:
    out = results_service.ensure_folder(db, survey)
    n = round(SIZE_M / 0.1)
    index = rng.random((1, n, n), dtype=np.float32)
    index[0, :50] = np.nan
    made = {
        ("orthomosaic", "photogrammetry_odm"): write(out / "orthomosaic_odm.tif", colours(4), 0.05, None, photometric="RGB"),
        ("dsm", "photogrammetry_odm"): write(out / "dsm_odm.tif", index * 10, 0.1, -9999.0),
        ("band_nir", "photogrammetry_gpu"): write(out / "band_nir.tif", rng.integers(1, 65535, (1, n, n), dtype=np.uint16), 0.1, 0),
        ("ndvi", "photogrammetry_gpu"): write(out / "ndvi.tif", index, 0.1, np.nan),
        ("alignment_check", "photogrammetry_gpu"): write(out / "alignment_check.tif", colours(3), 0.05, 0),  # not a map
        ("orthomosaic", "direct_georeferencing"): write(out / "orthomosaic_quick.tif", colours(3), 0.05, 0, photometric="RGB"),
        ("ndvi", "direct_georeferencing"): write(out / "ndvi_quick.tif", index, 0.1, np.nan),
    }
    with rasterio.open(made["band_nir", "photogrammetry_gpu"], "r+") as ds:
        ds.scales = (0.25,)
        ds.set_band_description(1, "nir relative reflectance")
    for (kind, source), path in made.items():
        db.add(models.SurveyAsset(survey_id=survey.id, asset_type=kind, source=source, format="tif", file_path=str(path)))
    db.commit()
    db.refresh(survey)
    return out


def check_copy(full: Path, copy: Path, outline: dict) -> None:
    with rasterio.open(full) as a, rasterio.open(copy) as b:
        assert a.crs == b.crs and a.dtypes[0] == b.dtypes[0]
        c0, r0 = (round(v) for v in ~a.transform * (b.transform.c, b.transform.f))
        assert b.transform.almost_equals(a.transform * rasterio.Affine.translation(c0, r0), 1e-6)  # the same pixel grid
        assert b.width < a.width and b.height < a.height
        src, dst = a.read(window=Window(c0, r0, b.width, b.height)), b.read()
        inside = geometry_mask([transform_geom("EPSG:4326", b.crs, outline)], dst.shape[1:], b.transform, invert=True)
        n = src.shape[0]
        assert inside.any() and not inside.all()
        assert np.array_equal(dst[:n][:, inside], src[:, inside], equal_nan=src.dtype.kind == "f")
        outside = dst[:, ~inside]
        if b.nodata is None:
            assert (outside == 0).all() and b.count == 4 and b.colorinterp[3].name == "alpha"
            assert np.array_equal(dst[3][inside] > 0, (src[:3] > 0).any(axis=0)[inside])
        else:
            assert (np.isnan(outside) if np.isnan(b.nodata) else outside == b.nodata).all()
        # every pixel of the outline is in the picture: nothing inside was cut off
        area = float(inside.sum()) * abs(b.transform.determinant)
        assert abs(area / shape(transform_geom("EPSG:4326", b.crs, outline)).area - 1) < 0.01


def test_copies_of_a_flight(db):
    survey = flight(db)
    out = give_maps(db, survey)
    update_field_boundary_from_images(db, survey.field, survey.images, survey.gcps)
    db.commit()
    outline = flight_outline(survey)
    assert json.dumps(outline.geometry) == survey.field.boundary_geojson  # the green line
    full = {p.name: p.read_bytes() for p in out.glob("*.tif")}
    assets = db.query(models.SurveyAsset).count()

    files = crop_service.crop_survey(db, survey)
    assert [(f.kind, f.layer) for f in files] == [
        ("detailed", "RGB"), ("detailed", "NIR"), ("detailed", "NDVI"), ("detailed", "DSM"), ("quick", "RGB"), ("quick", "NDVI")]
    assert files == crop_service.cropped_files(survey)
    detailed, quick = out / "Cropped_Detailed", out / "Cropped_Quick"
    for name, copy in {"orthomosaic_odm": detailed / "RGB_Detailed.tif", "band_nir": detailed / "NIR_Detailed.tif",
                       "ndvi": detailed / "NDVI_Detailed.tif", "dsm_odm": detailed / "DSM_Detailed.tif",
                       "orthomosaic_quick": quick / "RGB_Quick.tif", "ndvi_quick": quick / "NDVI_Quick.tif"}.items():
        check_copy(out / f"{name}.tif", copy, outline.geometry)
    with rasterio.open(detailed / "NIR_Detailed.tif") as ds:
        assert ds.scales == (0.25,) and ds.descriptions == ("nir relative reflectance",)
    feature = json.loads((quick / "boundary.geojson").read_text())["features"][0]
    assert shape(feature["geometry"]).equals(shape(outline.geometry)) and feature["properties"]["flight"] == "100ft"

    # the full maps and what the field map shows: as before
    assert {p.name: p.read_bytes() for p in out.glob("*.tif")} == full
    assert db.query(models.SurveyAsset).count() == assets
    assert sorted(p.name for p in out.iterdir() if p.is_dir()) == ["Cropped_Detailed", "Cropped_Quick"]  # no .part left

    # again: labels kept next to the pictures stay, QGIS's leftovers of the old picture go
    (detailed / "RGB_Detailed.txt").write_text("my labels")
    (detailed / "RGB_Detailed.tif.aux.xml").write_text("old statistics")
    crop_service.crop_survey(db, survey)
    assert (detailed / "RGB_Detailed.txt").read_text() == "my labels" and not (detailed / "RGB_Detailed.tif.aux.xml").exists()


def test_each_flight_its_own_line(db):
    first = flight(db)
    second = flight(db, "40ft", field=first.field, inset=20.0)
    update_field_boundary_from_images(db, first.field, second.images, second.gcps)  # the field has its latest flight's
    a, b = shape(flight_outline(first).geometry), shape(flight_outline(second).geometry)
    assert a.contains(b) and a.area > 1.5 * b.area
    assert json.dumps(flight_outline(second).geometry) == first.field.boundary_geojson

    # ground targets: found in the map or RTK points widen it, a handheld GPS reading does not
    lon, lat = lonlat(E0 + 30, N0 - 5)
    for rtk in (False, True):
        points = gcp_file_service.GcpFile([gcp_file_service.SurveyedPoint("N", lat, lon)], "csv-latlon", "EPSG:4326")
        gcp_file_service.attach(db, first, points, b"x", "points.csv", rtk)
        db.commit()
        db.refresh(first)
        assert len(first.gcps) == 1
        assert shape(flight_outline(first).geometry).contains(Point(lon, lat)) is rtk


def test_turned_map(db):
    """A map turned a little onto surveyed points keeps its turned pixel grid."""
    survey = flight(db)
    outline = flight_outline(survey).geometry
    source = write(_TMP / "turned.tif", rng.integers(1, 255, (1, 1200, 1200), dtype=np.uint8), 0.05, 0, turn=0.5)
    assert crop_service.crop_raster(source, _TMP / "turned_cut.tif", outline)
    check_copy(source, _TMP / "turned_cut.tif", outline)


def test_nothing_inside(db):
    survey = flight(db)
    outline = flight_outline(survey).geometry
    empty = write(_TMP / "empty.tif", np.zeros((1, 1200, 1200), np.uint8), 0.05, 0)
    assert not crop_service.crop_raster(empty, _TMP / "cut.tif", outline) and not (_TMP / "cut.tif").exists()
    moved = json.loads(json.dumps(outline))
    moved["coordinates"] = [[[x + 1, y] for x, y in moved["coordinates"][0]]]
    assert not crop_service.crop_raster(empty, _TMP / "cut.tif", moved) and not (_TMP / "cut.tif").exists()
    assert crop_service.crop_survey(db, survey) == []  # a flight with no map


def _run(db, survey, steps, pipeline):
    """One job, as job_runner's worker runs it."""
    job = processing_service.create_job(db, survey, steps)
    processing_service.queue(db, job)
    db.commit()
    job_runner._run(job.id, pipeline)
    db.expire_all()
    return db.get(models.ProcessingJob, job.id)


def test_jobs(db):
    survey = flight(db)
    job = _run(db, survey, processing_service.CROP_STEPS, processing_service.run_crop_job)
    assert job.status == "FAILED" and "nothing to crop" in job.error_message
    out = give_maps(db, survey)
    job = _run(db, survey, processing_service.CROP_STEPS, processing_service.run_crop_job)
    assert job.status == "COMPLETED" and len(crop_service.cropped_files(survey)) == 6

    # one file that cannot be read: the others are cropped, and the job says which one is missing
    (out / "band_nir.tif").write_bytes(b"not a map")
    (out / "Cropped_Detailed" / "RGB_Detailed.tif").unlink()
    job = _run(db, survey, processing_service.CROP_STEPS, processing_service.run_crop_job)
    assert job.status == "FAILED" and "NIR (detailed)" in job.error_message and "NDVI" not in job.error_message
    assert (out / "Cropped_Detailed" / "RGB_Detailed.tif").exists() and not (out / "Cropped_Detailed.part").exists()


def test_after_a_map(db):
    from app.services import analysis_service

    survey = flight(db)
    out = give_maps(db, survey)
    real = analysis_service.analyze_survey, crop_service.crop_survey
    analysis_service.analyze_survey = lambda *a: True
    try:
        settings.crop_maps = False
        processing_service._analyze_and_crop(db, survey)
        assert crop_service.cropped_files(survey) == []
        settings.crop_maps = True

        def full_disk(*_):
            raise OSError(28, "No space left on device")
        crop_service.crop_survey = full_disk
        processing_service._analyze_and_crop(db, survey)  # the map still counts as made
        crop_service.crop_survey = real[1]

        # checking crop health again does not crop an older flight by itself ...
        assert _run(db, survey, processing_service.ANALYSIS_STEPS, processing_service.run_analysis_job).status == "COMPLETED"
        assert crop_service.cropped_files(survey) == []
        processing_service._analyze_and_crop(db, survey)
        assert len(crop_service.cropped_files(survey)) == 6 and not crop_service.out_of_date(survey)

        # ... but copies cut along an outline that was replaced (a flight plan) are made again
        (x0, y0), (x1, y1) = lonlat(E0 + 25, N0 - 40), lonlat(E0 + 50, N0 - 20)
        plan = {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}
        boundary_file_service.attach(
            survey.field, boundary_file_service.Boundary(plan, 0.05, y0, x0, "KML outline"), b"<kml/>", "field.kml")
        db.commit()
        assert crop_service.out_of_date(survey)
        _run(db, survey, processing_service.ANALYSIS_STEPS, processing_service.run_analysis_job)
        assert not crop_service.out_of_date(survey)
        check_copy(out / "orthomosaic_odm.tif", out / "Cropped_Detailed" / "RGB_Detailed.tif", plan)
    finally:
        analysis_service.analyze_survey, crop_service.crop_survey = real
        settings.crop_maps = True


def test_previews(db):
    survey = flight(db)
    give_maps(db, survey)
    corners = [lonlat(E0 + x, N0 - y) for x, y in ((25, 15), (55, 15), (25, 45))]  # a field with three corners
    plan = {"type": "Polygon", "coordinates": [[*corners, corners[0]]]}
    boundary_file_service.attach(
        survey.field, boundary_file_service.Boundary(plan, 0.05, *corners[0][::-1], "KML outline"), b"<kml/>", "field.kml")
    db.commit()
    real = crop_service.preview, crop_service.PREVIEW_PX

    def cached():
        return sorted(p.name for p in settings.asset_previews_cache_dir.glob(f"cropped_{survey.id}_*"))

    def broken(*_):
        raise MemoryError
    try:
        crop_service.preview = broken
        assert len(crop_service.crop_survey(db, survey)) == 6 and cached() == []  # the copies do not depend on it
        crop_service.preview, crop_service.PREVIEW_PX = real[0], 200
        files = crop_service.crop_survey(db, survey)
        assert len(cached()) == 6
        for file in files:
            with rasterio.open(file.path) as ds, Image.open(crop_service.preview(survey.id, file)) as picture:
                assert picture.format == "WEBP" and picture.mode == "RGBA" and max(picture.size) == 200
                assert abs(picture.width / picture.height - ds.width / ds.height) < 0.02
                shown = np.asarray(picture)[..., 3] > 0  # the other half is see-through
                assert 0.45 < shown.mean() < 0.55 and (shown == (ds.dataset_mask(out_shape=shown.shape) > 0)).mean() > 0.97
        assert len(cached()) == 6

        # a newer copy gets its own picture, and the old one goes when the maps are cropped again
        before = crop_service.preview(survey.id, files[0])
        os.utime(files[0].path, (1e9, 1e9))
        assert crop_service.preview(survey.id, files[0]) != before and len(cached()) == 7
        crop_service.crop_survey(db, survey)
        assert len(cached()) == 6 and not any("1000000000" in name for name in cached())
        delete_survey_files(survey)
        assert cached() == []
    finally:
        crop_service.preview, crop_service.PREVIEW_PX = real


def test_zip(db):
    survey = flight(db, name="১০০ ft / June")
    give_maps(db, survey)
    crop_service.crop_survey(db, survey)
    (crop_service.folder(survey, "quick") / "my notes.txt").write_text("not a map")
    files = crop_service.archive_files(survey)
    top = f"{survey.results_folder}/Cropped_"
    assert "১০০-ft-June" in top and [name.removeprefix(top) for name, _ in files] == [
        "Detailed/boundary.geojson", "Quick/boundary.geojson", "Detailed/RGB_Detailed.tif", "Detailed/NIR_Detailed.tif",
        "Detailed/NDVI_Detailed.tif", "Detailed/DSM_Detailed.tif", "Quick/RGB_Quick.tif", "Quick/NDVI_Quick.tif"]
    content = {name: path.read_bytes() for name, path in files}

    real = zip_stream.LIMIT
    try:
        for zip_stream.LIMIT in (real, 100_000, 10):  # none, some and all of the files with sizes over the limit
            archive = zip_stream.ZipStream(files)
            crop_service.crop_survey(db, survey)  # the files are replaced before they are sent
            data = b"".join(archive)
            assert len(data) == archive.size
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                assert z.testzip() is None and {i.filename: z.read(i) for i in z.infolist()} == content
                # made on Unix, readable files: else Linux's unzip garbles Bengali names, or unpacks files nobody may open
                assert {(i.create_system, i.external_attr >> 16) for i in z.infolist()} == {(3, 0o100644)}
                made = datetime(*z.infolist()[2].date_time).timestamp()
                assert abs(made - files[2][1].stat().st_mtime) < 120
            content = {name: path.read_bytes() for name, path in files}
    finally:
        zip_stream.LIMIT = real

    # a flight from before the results folders: its day and name, not its id
    older = flight(db, name="60 feet")
    older.survey_date = datetime(2026, 6, 3)
    assert older.results_folder is None and results_service.label(older) == "2026-06-03_60-feet"


def test_api(db):
    def user(name, role):
        u = models.User(email=f"{name}@example.com", name=name, role=role, is_active=True,
                        password_hash=auth.hash_password("field-test-123"))
        db.add(u)
        db.flush()
        return u

    farmer, staff = user("ann", "farmer"), user("sam", "operator")
    survey = flight(db, owner=farmer)
    give_maps(db, survey)
    tokens = {u.name: auth.create_session(db, u) for u in (farmer, staff)}
    db.commit()
    client = TestClient(app)  # without "with": the API's startup checks Docker

    def call(method, path, who="sam"):
        return client.request(method, f"/api/surveys/{survey.id}/{path}", headers={"Authorization": f"Bearer {tokens[who]}"})

    assert call("GET", "cropped").json() == [] and call("GET", "cropped.zip").status_code == 404
    queued = []
    real, job_runner.submit = job_runner.submit, lambda job_id, pipeline, queue="quick": queued.append((job_id, pipeline, queue))
    try:
        assert call("POST", "crop", "ann").status_code == 403
        assert call("POST", "crop").status_code == 202 and call("POST", "crop").status_code == 409  # one at a time
    finally:
        job_runner.submit = real
    (job_id, pipeline, queue), = queued
    assert queue == "quick"
    job_runner._run(job_id, pipeline)

    maps = call("GET", "cropped").json()
    assert [m["filename"] for m in maps][:2] == ["RGB_Detailed.tif", "NIR_Detailed.tif"] and len(maps) == 6
    res = call("GET", "cropped/RGB_Quick.tif")
    assert res.status_code == 200 and len(res.content) == next(m["size_bytes"] for m in maps if m["filename"] == "RGB_Quick.tif")
    assert call("GET", "cropped/RGB_Quick.tif", "ann").status_code == 403
    for name in ("boundary.geojson", "orthomosaic_odm.tif", "..%2Forthomosaic_odm.tif"):
        assert call("GET", f"cropped/{name}").status_code == 404
        assert call("GET", f"cropped/{name}/preview").status_code == 404
    assert res.headers["content-disposition"] == f'attachment; filename="{survey.results_folder}_RGB_Quick.tif"'
    age = datetime.now(timezone.utc).replace(tzinfo=None) - datetime.fromisoformat(maps[0]["made_at"])
    assert 0 <= age.total_seconds() < 300

    picture = call("GET", "cropped/NIR_Detailed.tif/preview")
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(picture.content)).format == "WEBP"
    archive = call("GET", "cropped.zip")
    assert archive.status_code == 200 and int(archive.headers["content-length"]) == len(archive.content)
    assert archive.headers["content-disposition"] == f"attachment; filename*=utf-8''{quote(survey.results_folder)}_cropped.zip"
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert z.testzip() is None and len(z.infolist()) == 8
    assert {call("GET", path, "ann").status_code for path in ("cropped.zip", "cropped/NIR_Detailed.tif/preview")} == {403}
    assert client.get(f"/api/surveys/{survey.id}/cropped.zip").status_code == 401


def main():
    db = SessionLocal()
    try:
        test_copies_of_a_flight(db)
        test_each_flight_its_own_line(db)
        test_turned_map(db)
        test_nothing_inside(db)
        test_jobs(db)
        test_after_a_map(db)
        test_previews(db)
        test_zip(db)
        test_api(db)
    finally:
        db.close()
    print("cropped maps: all checks passed")


if __name__ == "__main__":
    main()
