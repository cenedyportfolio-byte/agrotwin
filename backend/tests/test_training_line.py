"""Training OP: a flight and an orthophoto from somebody's disk can do the same
(training_line, training_orthophotos.make_index).
- the same maps give the same pictures, whichever way they come
- the disk's orthophoto gets the line of the AgroTwin field on its ground; a
  copy that was cropped before is not cut again
- a line can be drawn, read from a file or taken from a field, for both
- once pictures are cut the line stays, so that maps cut later fit
- NDVI, NDRE and GNDVI are made from the bands, with their scale factors

Run (from backend/):  python -m tests.test_training_line
"""

import json
import shutil
import time

from tests import test_training_bands as field_maps  # first: it says where the test's data is
from tests.test_training_bands import (
    BANDS,
    E0,
    HIGH,
    INDICES,
    N0,
    OTHERS,
    UTM,
    WIDE,
    _TMP,
    info,
    other_map,
    rgb_map,
    stems,
)

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from rasterio import Affine
from rasterio.warp import transform

from app import auth, models
from app.database import SessionLocal
from app.main import app
from app.services import (
    crop_service,
    processing_service,
    results_service,
    training_jobs,
    training_line,
    training_orthophotos,
    training_service,
)
from app.services.survey_service import update_field_boundary_from_images

HERE = _TMP / "line"
HERE.mkdir()
TRAINING = training_orthophotos.settings.training_dir


def lonlat(points, turn: float = 0.0) -> list[list[float]]:
    """Places in the field (metres right and down from the map's corner) as a closed GeoJSON ring."""
    place = Affine.translation(E0, N0) * Affine.rotation(turn) * Affine.scale(1, -1)
    x, y = zip(*(place * p for p in [*points, points[0]]))
    return [list(p) for p in zip(*transform(UTM, "EPSG:4326", x, y))]


def apart(ring, other) -> float:
    """How far the corners of two rings lie from each other at most; they may begin at another one."""
    assert len(ring) == len(other)
    return max(min(np.hypot(x - a, y - b) for a, b in other) for x, y in ring)


def client(db):
    tokens = {}
    for name, role in (("lin", "admin"), ("tom", "operator")):
        user = models.User(email=f"{name}@x.org", password_hash=auth.hash_password("password-1"), role=role)
        db.add(user)
        db.flush()
        tokens[name] = auth.create_session(db, user)
    db.commit()
    web = TestClient(app)  # without "with": the API's startup checks Docker

    def call(method, path, who="lin", **kw):
        return web.request(method, f"/api/training/{path}", headers={"Authorization": f"Bearer {tokens[who]}"}, **kw)

    return call


def add(call, path, name, layer=None):
    content = path.read_bytes()
    what = {"filename": f"{name}.tif"} if layer is None else {"filename": path.name, "belongs_to": name, "layer": layer}
    up = f"uploads/{call('POST', 'uploads', json={**what, 'size_bytes': len(content)}).json()['upload_id']}"
    call("POST", f"{up}?offset=0", files={"file": content})
    res = call("POST", f"{up}/finish")
    assert res.status_code == 201, res.text
    return res.json()


def cut(call, at, options) -> list[dict]:
    before = {s["name"] for s in call("GET", at).json()["sets"]}
    res = call("POST", f"{at}/sets", json=options)
    assert res.status_code == 202, res.text
    for _ in range(300):
        job = call("GET", f"{at}/job").json()
        if job["finished_at"] and job["status"] in ("COMPLETED", "FAILED"):
            assert job["status"] == "COMPLETED", job
            return [s for s in call("GET", at).json()["sets"] if s["name"] not in before]
        time.sleep(0.05)
    raise AssertionError("not finished")


def test_same_as_a_flight(db, call):
    survey = field_maps.flight(db, "both ways", turn=2.0)
    update_field_boundary_from_images(db, survey.field, survey.images)
    db.commit()
    out = results_service.outputs_dir(survey)
    add(call, out / "orthomosaic_odm.tif", "Disk")
    for band in BANDS:
        layers = add(call, out / f"{field_maps.ASSET[band]}.tif", "Disk", band)["layers"]
    assert layers == list(BANDS)
    for index in INDICES:
        res = call("POST", f"orthophotos/Disk/layers/{index}")
        assert res.status_code == 201, res.text
    assert res.json()["layers"] == list(OTHERS)
    for index in INDICES:  # as the flight's own, which here was calculated before the bands were rounded
        with rasterio.open(TRAINING / "Disk" / f"Disk_{index}.tif") as made, rasterio.open(out / f"{index.lower()}.tif") as own:
            assert made.transform == own.transform and made.dtypes == own.dtypes and np.isnan(made.nodata)
            assert np.allclose(made.read(1), own.read(1), rtol=0, atol=2e-4, equal_nan=True)

    about = call("GET", "orthophotos/Disk").json()
    theirs = call("GET", f"flights/{survey.id}").json()
    assert about["area"] == theirs["area"] == "field" and about["can_have_line"] and theirs["can_have_line"]
    assert about["line"] == {**theirs["line"], "made_from": "field", "name": "North 40"}
    assert theirs["line"]["made_from"] == "photos" and 0.013 < theirs["line"]["area_hectares"] < 0.015  # 14 x 10 m
    assert not about["line"]["chosen"] and not (TRAINING / "Disk" / training_service.LINE).exists()

    options = training_service.Options(also=OTHERS, tile_px=256)
    flight = training_service.flight(db, survey)
    own = {name.removeprefix(f"{flight.label}_"): flight.root / name for name in training_service.make(flight, options)}
    made = cut(call, "orthophotos/Disk", {"kind": "added", "layer": "", "also": OTHERS, "tile_px": 256})
    assert len(made) == len(own) == 16
    for s in made:
        folder, other = TRAINING / "Disk" / s["name"], own[s["name"].removeprefix("Disk_")]
        a, b = sorted((folder / "images").iterdir()), sorted((other / "images").iterdir())
        assert [p.name.removeprefix("Disk") for p in a] == [p.name.removeprefix(flight.label) for p in b] and len(a) > 4
        assert (s["rows"], s["columns"], s["left_out"]) == tuple(info(other)[k] for k in ("rows", "columns", "left_out"))
        if s["options"]["layer"] not in INDICES:
            assert [p.read_bytes() for p in a] == [p.read_bytes() for p in b], s["name"]
    # the line stays from now on, also when the field gets another one
    kept = call("GET", "orthophotos/Disk").json()["line"]
    assert kept == {**about["line"], "chosen": True}
    survey.field.boundary_geojson = json.dumps({"type": "Polygon", "coordinates": [lonlat([(3, 3), (21, 3), (21, 17), (3, 17)])]})
    db.commit()
    assert call("GET", "orthophotos/Disk").json()["line"] == kept
    again = call("POST", "orthophotos/Disk/estimate", json={"kind": "added", "layer": "NIR", "tile_px": 256}).json()
    assert len(again["already"]) == 2
    assert call("DELETE", "orthophotos/Disk/line").status_code == 204  # back to the field's, as it is now
    now = call("GET", "orthophotos/Disk").json()["line"]
    assert not now["chosen"] and now["area_hectares"] > kept["area_hectares"] * 1.5
    assert call("DELETE", "orthophotos/Disk/line").status_code == 204
    return survey


def test_whole_map_first(db, call, survey):
    """A map that ends at a field line is not cut again along one like it."""
    source = rgb_map(HERE / "whole.tif")
    cropped = HERE / "cropped.tif"
    ring = lonlat([(3.4, 3.3), (20.5, 3.1), (20.7, 16.8), (3.2, 16.6)])  # another flight's, some decimetres off
    assert crop_service.crop_raster(source, cropped, {"type": "Polygon", "coordinates": [ring]}, rgb=True)
    for path, area in ((source, "field"), (cropped, "full")):
        add(call, path, path.stem)
        about = call("GET", f"orthophotos/{path.stem}").json()
        assert about["line"]["name"] == "North 40" and about["area"] == area, (path.stem, about["line"], about["area"])
    # an orthophoto whose whole map was cut before AgroTwin knew its field: what comes next fits those pictures
    whole = {"kind": "added", "layer": "", "tile_px": 512, "format": "jpg"}
    (made,) = cut(call, "orthophotos/whole", {**whole, "area": "full"})
    about = call("GET", "orthophotos/whole").json()
    assert about["area"] == "full" and about["line"]["name"] == "North 40"
    assert call("DELETE", f"orthophotos/whole/sets/{made['name']}").status_code == 200
    assert call("GET", "orthophotos/whole").json()["area"] == "field"
    # unless somebody says that this line is wanted
    assert call("PUT", "orthophotos/cropped/line", json={"field_id": survey.field_id}).status_code == 204
    assert call("GET", "orthophotos/cropped").json()["area"] == "field"
    # a field somewhere else, one that only touches the map, one without an area: not this map's
    for boundary in (lonlat([(900, 3), (921, 3), (921, 17)]), lonlat([(20, 3), (80, 3), (80, 17), (20, 17)]), None):
        shape = {"type": "Polygon", "coordinates": [boundary]} if boundary else {"type": "LineString", "coordinates": ring[:2]}
        db.add(models.Field(farm_id=survey.field.farm_id, name="Other", boundary_geojson=json.dumps(shape)))
    # one that is more like the map comes first
    db.add(models.Field(farm_id=survey.field.farm_id, name="Larger",
                        boundary_geojson=json.dumps({"type": "Polygon", "coordinates": [lonlat([(2, 2), (22, 2), (22, 18), (2, 18)])]})))
    db.commit()
    assert [f["name"] for f in call("GET", "orthophotos/whole/line").json()["fields"]] == ["Larger", "North 40"]
    assert call("GET", "orthophotos/whole").json()["line"]["name"] == "Larger"


def test_draw(db, call, survey):
    """On a turned map: what is drawn on the picture is what is cut."""
    add(call, rgb_map(HERE / "turned.tif", turn=2.0), "Turned")
    options = {"kind": "added", "layer": "", "tile_px": 256, "format": "tif", "max_empty_percent": 95}
    for at, layer in (("orthophotos/Turned", {}), (f"flights/{survey.id}", {"kind": "detailed", "layer": "RGB"})):
        picture = call("GET", f"{at}/line/picture")
        assert picture.headers["content-type"] == "image/webp" and picture.content[8:12] == b"WEBP"
        drawn = [[(5, 4), (18, 4), (18, 15), (11, 9), (5, 15)], [(7, 6), (9, 6), (9, 8), (7, 8)]]  # metres; with a hole
        rings = [[(x / WIDE, y / HIGH) for x, y in ring] for ring in drawn]
        assert call("PUT", f"{at}/line", json={"rings": rings}).status_code == 204
        there = call("GET", f"{at}/line").json()
        assert (there["width"], there["height"]) == (1200, 1000) and there["line"]["made_from"] == "drawn" and there["line"]["chosen"]
        assert [len(r) for r in there["rings"]] == [5, 4]
        assert all(apart(ring, back) < 1e-6 for ring, back in zip(rings, there["rings"]))
        hectares = (13 * 11 - 13 * 6 / 2 - 4) / 10_000
        assert abs(there["line"]["area_hectares"] - hectares) < 2e-4
        if at.startswith("flights"):
            source = training_service.flight(db, survey)
            names = training_service.make(source, training_service.Options(**{**options, **layer}))
            root = source.root
        else:
            names, root = [s["name"] for s in cut(call, at, {**options, **layer})], TRAINING / "Turned"
        (name,) = names
        import cv2

        want = np.zeros((1000, 1200), np.uint8)
        cv2.fillPoly(want, [np.round(np.array(r) * (1200, 1000)).astype(np.int32) for r in rings], 1)
        for x, y, path in ((int(r[3]), int(r[4]), root / name / "images" / f"{r[0]}.tif") for r in field_maps.rows(root / name)):
            with rasterio.open(path) as src:
                got = src.read(4) > 0
            line = want[y:y + 256, x:x + 256].astype(bool)
            line[:, :max(0, 60 - x)] = False  # no photo there
            assert (got != line).mean() < 0.01, path

    # what is no line is refused, and the last one stays
    a, b, c, d = [0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]
    for bad, reason in (({"rings": [[a, c, b, d]]}, "crosses itself"), ({"rings": [[a, b]]}, "three corners"), ({}, "three corners"),
                        ({"rings": [[a, a, a]]}, "crosses itself"), ({"rings": [[[2, 2], [3, 2], [3, 3]]]}, "another place"),
                        ({"rings": [[a, b, [1e9, 0]]]}, "less than"), ({"rings": [[a, b, c + d]]}, "")):
        res = call("PUT", "orthophotos/Turned/line", json=bad)
        assert res.status_code == 422 and reason in res.text, (bad, res.text)
    assert call("PUT", "orthophotos/Turned/line", json={"field_id": "nobody's"}).status_code == 404
    assert call("GET", "orthophotos/Turned").json()["line"] == there["line"]
    # the flight's own line, its field and its cropped copies know nothing of it
    assert training_line.first_area(source, source.line(), []) == "field" and source.automatic().made_from == "photos"
    assert call("DELETE", f"flights/{survey.id}/line").status_code == 204
    assert call("GET", f"flights/{survey.id}").json()["line"]["made_from"] == "photos"


def test_files(call):
    ring = lonlat([(4, 4), (20, 4), (20, 16), (4, 16)])
    geojson = json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}).encode()
    kml = ("<kml xmlns='http://www.opengis.net/kml/2.2'><Placemark><Polygon><outerBoundaryIs><LinearRing><coordinates>"
           + " ".join(f"{x:.9f},{y:.9f},0" for x, y in ring)
           + "</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark></kml>").encode()
    at = "orthophotos/whole"
    for name, content in (("C:\\maps\\boundary.geojson", geojson), ("north.kml", kml)):
        assert call("POST", f"{at}/line/file", files={"file": (name, content)}).status_code == 204
        there = call("GET", f"{at}/line").json()
        assert there["line"]["made_from"] == "file" and name.endswith(there["line"]["name"]) and "maps" not in there["line"]["name"]
        assert abs(there["line"]["area_hectares"] - 0.0192) < 2e-4
        assert apart(there["rings"][0], [(x / WIDE, y / HIGH) for x, y in ((4, 4), (20, 4), (20, 16), (4, 16))]) < 1e-5
    elsewhere = kml.replace(b"-85.", b"-84.")
    assert elsewhere != kml
    for content, reason in ((b"PK", "could not be read"), (geojson[:-9], "complete"), (elsewhere, "another place"), (b"", "empty")):
        res = call("POST", f"{at}/line/file", files={"file": ("x.kml", content)})
        assert res.status_code == 422 and reason in res.json()["detail"], res.text
    assert call("GET", at).json()["line"]["name"] == "north.kml"
    # AgroTwin's own boundary.geojson, put into the folder by hand; and one that somebody broke
    path = TRAINING / "whole" / training_service.LINE
    path.write_bytes(geojson)
    line = call("GET", at).json()["line"]
    assert (line["made_from"], line["name"], line["chosen"]) == ("file", None, True)
    for broken in (b"", b"[]", b'{"features": []}', b'{"features": [{"geometry": {"type": "Polygon", "coordinates": [[[1]]]}}]}',
                   b'{"features": [{"geometry": null}]}', b'{"features": [5]}'):
        path.write_bytes(broken)
        assert call("GET", at).json()["line"]["made_from"] == "field", broken
    # it goes with the orthophoto
    assert call("DELETE", at).json()["files_left"] == 0 and not path.parent.exists()


def test_limits(db, call, survey):
    at = "orthophotos/Turned"
    # not while pictures are cut inside it
    job = training_jobs.Job("cut", "Turned", models.ProcessingJob(
        survey_id="Turned", status="PROCESSING", current_step="training_tiles", steps_json="[]",
        created_at=processing_service.utcnow()))
    before, training_jobs._jobs["cut", "Turned"] = training_jobs._jobs["cut", "Turned"], job
    try:
        assert [call("PUT", f"{at}/line", json={}).status_code, call("DELETE", f"{at}/line").status_code,
                call("POST", f"{at}/line/file", files={"file": b"x"}).status_code] == [409] * 3
    finally:
        training_jobs._jobs["cut", "Turned"] = before
    for method, path in (("GET", f"{at}/line"), ("GET", f"{at}/line/picture"), ("PUT", f"{at}/line"), ("DELETE", f"{at}/line"),
                         ("POST", f"{at}/line/file"), ("POST", f"{at}/layers/NDVI")):
        assert call(method, path, "tom").status_code == 403, path

    # a file without coordinates: no line, but its pictures as before
    add(call, rgb_map(HERE / "nowhere.tif", crs=None), "Nowhere")
    about = call("GET", "orthophotos/Nowhere").json()
    assert (about["line"], about["can_have_line"], about["area"]) == (None, False, "full")
    for res in (call("GET", "orthophotos/Nowhere/line"), call("GET", "orthophotos/Nowhere/line/picture"),
                call("PUT", "orthophotos/Nowhere/line", json={"rings": [[[0, 0], [1, 0], [1, 1]]]}),
                call("PUT", "orthophotos/Nowhere/line", json={"field_id": survey.field_id})):
        assert res.status_code == 422 and "no coordinates" in res.json()["detail"], res.text
    assert len(cut(call, "orthophotos/Nowhere", {"kind": "added", "layer": "", "area": "full", "tile_px": 256})) == 2


def test_indices(call):
    """From bands with scale factors, one of them in other pixels, and empty where a band is."""
    add(call, rgb_map(HERE / "Mix.tif"), "Mix")
    assert "needs the NIR and RED maps" in call("POST", "orthophotos/Mix/layers/NDVI").json()["detail"]
    add(call, other_map("NIR", HERE / "nir.tif", hole=15.0), "Mix", "NIR")
    with rasterio.open(other_map("RED", HERE / "red.tif")) as src:  # moved by a third of a pixel
        profile, red, scale = src.profile, src.read(), src.scales
    profile.update(transform=profile["transform"] * Affine.translation(1 / 3, 1 / 3))
    x, y = field_maps.centres(red.shape[2], red.shape[1], field_maps.COARSE)
    red[0] = (field_maps.truth("RED", x + 0.01, y + 0.01) / field_maps.SCALE["RED"]).round()
    with rasterio.open(HERE / "red2.tif", "w", **profile) as dst:
        dst.scales = scale
        dst.write(red)
    add(call, HERE / "red2.tif", "Mix", "RED")
    assert call("POST", "orthophotos/Mix/layers/NDVI").json()["layers"] == ["RED", "NIR", "NDVI"]
    with rasterio.open(TRAINING / "Mix/Mix_NDVI.tif") as src:
        made, there = src.read(1), src.read_masks(1) > 0
    assert there[3:-3, 3 : round(15 / 0.03) - 1].all() and not there[:, round(15 / 0.03) :].any()
    off = np.abs(made - field_maps.truth("NDVI", x, y))[5:-5, 5:490]
    assert np.median(off) < 0.002 and off.max() < 0.05, (np.median(off), off.max())
    for index, reason in (("NDVI", "already"), ("GNDVI", "NIR and GREEN"), ("SAVI", "can't make SAVI"), ("NIR", "already"),
                          ("GREEN", "can't make GREEN"), ("X_1", "short name")):
        res = call("POST", f"orthophotos/Mix/layers/{index}")
        assert res.status_code == 422 and reason in res.json()["detail"], (index, res.text)
    assert call("POST", "orthophotos/Nobody/layers/NDVI").status_code == 404
    # a band that can't be read leaves nothing behind
    shutil.copy(HERE / "red2.tif", TRAINING / "Mix/Mix_GREEN.tif")
    with (TRAINING / "Mix/Mix_GREEN.tif").open("r+b") as fh:
        fh.truncate(40_000)
    assert "could not be made" in call("POST", "orthophotos/Mix/layers/GNDVI").json()["detail"]
    assert not list((TRAINING / ".uploads").iterdir()) and not (TRAINING / "Mix/Mix_GNDVI.tif").exists()


def main():
    db = SessionLocal()
    try:
        call = client(db)
        survey = test_same_as_a_flight(db, call)
        test_whole_map_first(db, call, survey)
        test_draw(db, call, survey)
        test_files(call)
        test_limits(db, call, survey)
        test_indices(call)
    finally:
        db.close()
    shutil.rmtree(_TMP, ignore_errors=True)  # stays when a check fails, to be looked at
    print("training line: all checks passed")


if __name__ == "__main__":
    main()
