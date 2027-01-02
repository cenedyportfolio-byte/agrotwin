"""The addresses of Training OP for the page (routers training_labels and
training_models; the older ones are in test_training_service and _line):
- all of them are for admins only
- labels: read, save, two people at once, classes, import, ZIPs, on the map
- enhancing and the AI run as jobs that can be stopped; nothing they work with can be deleted meanwhile
- the maps come in tiles
- models: the list, downloading, training, and the file of a trained one

Run (from backend/):  python -m tests.test_training_routes
"""

import io
import json
import re
import threading
import time
import zipfile

from tests.training_field import SIDE, cut, orthophoto, weeds_in  # first: it sets AgroTwin's folder

import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import auth, models  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import (  # noqa: E402
    results_service,
    training_ai,
    training_jobs,
    training_learn,
    training_models,
)
from app.services.training_labels import Shape  # noqa: E402
from app.services.training_typed import Wish  # noqa: E402

tokens: dict[str, str] = {}
web = TestClient(app)  # without "with": the API's startup checks Docker


def call(method: str, path: str, who: str = "lin", expect: int | None = None, **more):
    head = {"Authorization": f"Bearer {tokens[who]}"} if who else {}
    answer = web.request(method, path if path.startswith("/") else f"/api/training/{path}", headers=head, **more)
    assert expect is None or answer.status_code == expect, (method, path, answer.status_code, answer.text[:500])
    return answer


def people() -> str:
    """Accounts, and a farmer's flight: its id."""
    db = SessionLocal()
    for name, role in (("lin", "admin"), ("tom", "operator"), ("ann", "farmer")):
        user = models.User(email=f"{name}@x.org", password_hash=auth.hash_password("password-1"), role=role)
        db.add(user)
        db.flush()
        tokens[name] = auth.create_session(db, user)
        if role == "farmer":
            survey = models.Survey(name="June", field=models.Field(name="North", farm=models.Farm(name="F", owner=user)))
            db.add(survey)
    db.commit()
    return survey.id


def until_done(path: str) -> dict:
    for _ in range(400):
        job = call("GET", path, expect=200).json()
        if job and job["status"] in ("COMPLETED", "FAILED"):
            assert job["status"] == "COMPLETED", job
            return job
        time.sleep(0.05)
    raise AssertionError("not finished")


def test_admins_only():
    """Every address that exists, also those somebody adds later."""
    ours = [(method, path) for path, methods in app.openapi()["paths"].items() if path.startswith("/api/training") for method in methods]
    assert len(ours) > 45
    for method, path in ours:
        path = re.sub(r"\{where\}", "orthophotos", path)
        path = re.sub(r"\{\w+\}", "1", path)
        for who, code in (("", 401), ("tom", 403)):
            call(method.upper(), path, who, code)


def test_labels(at: str, project):
    with_weeds = [p for p in project.pictures if weeds_in(p)]
    first, second = with_weeds[:2]
    seen = call("GET", f"{at}/labels", expect=200).json()
    assert seen["size"] == SIDE and len(seen["images"]) == len(project.pictures) and [c["name"] for c in seen["classes"]] == ["weed"]
    empty = call("GET", f"{at}/labels/images/{first.name}", expect=200).json()
    assert (empty["shapes"], empty["checked"], empty["state"]) == ([], False, "open")
    shapes = [{"label": "weed", "points": [list(p) for p in s.points]} for s in weeds_in(first)]
    put = f"{at}/labels/images/{first.name}"
    saved = call("PUT", put, expect=200, json={"shapes": shapes, "checked": False, "revision": empty["revision"]}).json()
    assert saved["state"] == "started" and saved["shapes"][0]["points"] == shapes[0]["points"]
    # somebody else began with the empty picture: they get to see what is there, and nothing is lost
    changed = call("PUT", put, expect=409, json={"shapes": [], "checked": True, "revision": empty["revision"]}).json()
    assert changed["now"]["shapes"] == saved["shapes"] and changed["now"]["revision"] == saved["revision"]
    call("PUT", put, expect=200, json={"shapes": shapes, "checked": True, "revision": saved["revision"]})
    for wrong in ({"label": "", "points": shapes[0]["points"]}, {"label": "weed", "points": [[1, 1], [2, 2]]},
                  {"label": "weed", "points": [[1, 1], [2, 2], [1e9, 3]]}):
        call("PUT", put, expect=422, json={"shapes": [wrong], "checked": True})
    file = project.folder / "json" / f"{first.name}.json"
    good = file.read_bytes()
    file.write_bytes(good[:40])  # half written by another program: nobody draws over it, and the other images go on
    assert "can't be read" in call("GET", put, expect=422).json()["detail"]
    assert "can't be read" in call("PUT", put, expect=422, json={"shapes": [], "checked": True}).json()["detail"]
    assert file.read_bytes() == good[:40] and len(call("GET", f"{at}/labels", expect=200).json()["images"]) == len(project.pictures)
    file.write_bytes(good)
    call("GET", f"{at}/labels/images/nothing", expect=404)
    call("PUT", f"{at}/labels/images/nothing", expect=404, json={"shapes": shapes, "checked": True})
    call("GET", f"{at.replace(project.group, 'nothing')}/labels", expect=404)
    call("GET", "orthophotos/nothing/groups/x/labels", expect=404)
    call("GET", "flights/nothing/groups/x/labels", expect=404)

    classes = [{"name": "weed", "color": "#ff2bd6", "was": "weed"}, {"name": "pigweed", "color": "#00e5ff"}]
    assert [c["name"] for c in call("PUT", f"{at}/labels/classes", expect=200, json=classes).json()["classes"]] == ["weed", "pigweed"]
    assert "in use" in call("PUT", f"{at}/labels/classes", expect=422, json=classes[1:]).json()["detail"]
    call("PUT", f"{at}/labels/images/{second.name}", expect=200, json={"shapes": [{**shapes[0], "label": "pigweed"}], "checked": False})
    assert call("POST", f"{at}/labels/finish", expect=200, json={"names": None}).json() == {"changed": 1}
    on_map = call("GET", f"{at}/labels/map", expect=200).json()
    assert len(on_map["shapes"]) == len(shapes) + 1 and on_map["shapes"][0][2:4] == [
        round(shapes[0]["points"][0][0] + first.x, 1), round(shapes[0]["points"][0][1] + first.y, 1)]


def files_in(answer) -> dict[str, bytes]:
    assert answer.headers["content-length"] == str(len(answer.content)) and "attachment" in answer.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        assert archive.testzip() is None
        return {name: archive.read(name) for name in archive.namelist()}


def test_files(at: str, project):
    own = files_in(call("GET", f"{at}/labels/download", expect=200))
    assert {"json", "yolo"} <= {name.split("/")[-2] for name in own if name.count("/")} and any(n.endswith("coco.json") for n in own)
    shown = call("GET", f"{at}/labels", expect=200).json()["shown"]
    photos = next(s["name"] for s in shown if s["scale"] == 1 and s["method"] is None)
    made = files_in(call("GET", f"{at}/dataset", expect=200, params={"set": photos, "val_percent": 50}))
    assert sum(n.endswith((".jpg", ".png")) for n in made) == 2 and any(n.endswith("data.yaml") for n in made)
    call("GET", f"{at}/dataset", expect=422, params={"set": "nothing"})
    call("GET", f"{at}/dataset", expect=422, params={"set": photos, "val_percent": 80})
    # labels from another program, for a picture that has none and one that has
    third = next(p for p in project.pictures if weeds_in(p) and not project.labels(p.name).shapes)
    line = "0 0.1 0.1 0.3 0.1 0.3 0.3"
    done = call("POST", f"{at}/labels/import", expect=200, files=[
        ("files", ("classes.txt", b"pigweed\n")), ("files", (f"{third.name}.txt", line.encode())), ("files", ("another.txt", line.encode()))]).json()
    assert done == {"images": 1, "kept": 0, "unknown": 1, "shapes": 1}
    got = call("GET", f"{at}/labels/images/{third.name}", expect=200).json()
    assert [s["label"] for s in got["shapes"]] == ["pigweed"]
    call("POST", f"{at}/labels/import", expect=422, files=[("files", ("a.zip", b"no zip"))])


def test_enhance(at: str, source_at: str):
    photos = next(s for s in call("GET", source_at, expect=200).json()["sets"] if s["options"]["layer"] in ("", "RGB") and s["options"]["format"] == "jpg")
    name = call("GET", f"{at}/labels", expect=200).json()["images"][0]["name"]
    part = call("GET", f"{at}/compare", expect=200, params={"name": f"{name}.jpg", "method": "bicubic", "scale": 2, "size": 64})
    assert part.headers["content-type"] == "image/webp" and Image.open(io.BytesIO(part.content)).size == (128, 128)
    for more in ({"method": "magic", "scale": 2}, {"method": "bicubic", "scale": 3}, {"method": "localsr", "scale": 2}):
        call("GET", f"{at}/compare", expect=422, params={"name": f"{name}.jpg", **more})
    assert "Download it" in call("POST", f"{at}/enhance", expect=422, json={"method": "localsr", "scale": 2}).json()["detail"]
    call("POST", f"{at}/enhance", expect=422, json={"method": "bicubic", "scale": 8})
    assert call("GET", f"{at}/jobs/enhance", expect=200).json() is None
    job = call("POST", f"{at}/enhance", expect=202, json={"method": "bicubic", "scale": 2}).json()
    assert job["kind"] == "enhance"
    until_done(f"{at}/jobs/enhance")
    there = call("GET", source_at, expect=200).json()["sets"]
    larger = next(s for s in there if s["enhanced"])
    assert larger["enhanced"]["scale"] == 2 and larger["images"] == photos["images"]

    maps = call("GET", f"{at}/maps", expect=200).json()
    assert [(m["layer"], m["scale"], m["method"]) for m in maps] == [("", 1, None), ("NIR", 0.5, None), ("", 2, "bicubic")]
    high = maps[-1]
    for found in maps:
        tile = call("GET", f"{at}/maps/{found['id']}/tiles/0/0/0", expect=200)
        assert Image.open(io.BytesIO(tile.content)).size == (512, 512) and "immutable" in tile.headers["cache-control"]
    meta = call("GET", f"{at}/maps/{high['id']}/web/tilemeta.json", expect=200).json()
    zoom = meta["maxzoom"]
    west, _, _, north = meta["bounds"]
    row = (1 - np.arcsinh(np.tan(np.radians(north - 5e-5))) / np.pi) / 2
    tile = call("GET", f"{at}/maps/{high['id']}/web/{zoom}/{int((west + 5e-5 + 180) / 360 * 2**zoom)}/{int(row * 2**zoom)}.webp", expect=200)
    assert np.asarray(Image.open(io.BytesIO(tile.content)).convert("RGBA"))[..., 3].any()
    call("GET", f"{at}/maps/nothing/tiles/0/0/0", expect=404)
    call("GET", f"{at}/maps/{high['id']}/tiles/99/0/0", expect=404)

    # a band, as pictures and with what was measured
    part = call("GET", f"{at}/compare", expect=200, params={"name": f"{name}.jpg", "method": "bicubic", "scale": 2, "size": 64, "layer": "NIR"})
    picture = np.asarray(Image.open(io.BytesIO(part.content)).convert("RGB")).astype(int)
    assert picture.shape == (128, 128, 3) and np.abs(picture[..., 0] - picture[..., 2]).max() <= 2  # grey
    call("GET", f"{at}/compare", expect=422, params={"name": f"{name}.jpg", "method": "bicubic", "scale": 2, "layer": "NDVI"})
    band = {"method": "bicubic", "scale": 2, "layers": ["NIR"], "values": True}
    for wrong in ({"layers": []}, {"layers": ["NDVI"]}, {"method": "realesrgan"}):
        call("POST", f"{at}/enhance", expect=422, json=band | wrong)
    call("POST", f"{at}/enhance", expect=202, json=band)
    until_done(f"{at}/jobs/enhance")
    new = {(s["options"]["layer"], s["options"]["format"]) for s in call("GET", source_at, expect=200).json()["sets"] if s["enhanced"]}
    assert new == {("", "jpg"), ("NIR", "jpg"), ("NIR", "tif")}
    found = call("GET", f"{at}/maps", expect=200).json()[-1]
    assert (found["layer"], found["scale"], found["method"]) == ("NIR", 2, "bicubic")
    call("GET", f"{at}/maps/{found['id']}/tiles/0/0/0", expect=200)
    assert "there already" in call("POST", f"{at}/enhance", expect=422, json=band).json()["detail"]


def test_ai(at: str, source_at: str, project):
    """Jobs, and what may not be done while one runs."""
    weed = weeds_in(project.pictures[0])[0]
    x, y = np.mean(weed.points, axis=0).tolist()
    found = call("POST", f"{at}/outline", expect=200, json={"name": project.pictures[0].name, "points": [[x, y, 1]]}).json()
    assert found["by"] == "colour" and len(found["outlines"][found["best"]]) > 4
    call("POST", f"{at}/outline", expect=422, json={"name": project.pictures[0].name})
    call("POST", f"{at}/outline", expect=404, json={"name": "nothing", "points": [[x, y, 1]]})
    for how in ({"how": "similar"}, {"how": "model", "model": "nothing"}, {"how": "typed"}, {"how": "typed", "text": "weeds", "ai": "words"},
                {"how": "typed", "text": "x" * 301, "ai": "words"}, {"how": "typed", "text": "weeds", "ai": "gpt"}):
        call("POST", f"{at}/label-all", expect=422, json=how)
        call("POST", f"{at}/find", expect=422, json={"name": project.pictures[0].name, **how})

    asked = []
    typed = {"how": "typed", "text": "find weeds", "ai": "vlm", "label": "weed", "confidence": 0.5}
    real = training_ai.finder, training_ai.find
    training_ai.finder, training_ai.find = lambda *args: asked.append(args[1:]), lambda *_: [
        Shape("weed", "rectangle", ((200, 200), (230, 200), (230, 230), (200, 230)), True, 0.6)]
    try:
        (one,) = call("POST", f"{at}/find", expect=200, json={"name": project.pictures[0].name, **typed}).json()
    finally:
        training_ai.finder, training_ai.find = real
    assert (one["ai"], one["score"], one["type"]) == (True, 0.6, "rectangle") and asked == [("typed", None, Wish("find weeds", "vlm", "weed"))]

    go_on = threading.Event()
    real = training_ai.label_all, training_ai.check_finder
    training_ai.check_finder = lambda *_: None

    def work(*_):
        while not go_on.wait(0.02):
            training_jobs.report(1, 2, "images")
        return {"images": 3, "found": 5, "with_finds": 2}

    training_ai.label_all = work
    try:
        job = call("POST", f"{at}/label-all", expect=202, json={"how": "similar"}).json()
        assert "already" in call("POST", f"{at}/label-all", expect=409, json={"how": "similar"}).json()["detail"]
        for method, path, more in (("PUT", "labels/classes", {"json": [{"name": "x", "color": "#ffffff"}]}), ("DELETE", "labels/ai", {}),
                                   ("POST", "labels/finish", {"json": {"names": None}})):
            assert "AI is labelling" in call(method, f"{at}/{path}", expect=409, **more).json()["detail"]
        sets = [s["name"] for s in call("GET", source_at, expect=200).json()["sets"]]
        assert "running job" in call("DELETE", f"{source_at}/sets/{sets[0]}", expect=409).json()["detail"]
        call("DELETE", source_at, expect=409)
        call("PUT", f"{at}/labels/images/{project.pictures[-1].name}", expect=200, json={"shapes": [], "checked": True})  # labelling goes on
        call("POST", f"jobs/{job['id']}/stop", expect=204)
        for _ in range(200):
            if call("GET", f"{at}/jobs/label", expect=200).json() is None:
                break
            time.sleep(0.02)
        call("POST", f"jobs/{job['id']}/stop", expect=404)
        go_on.set()
        call("POST", f"{at}/label-all", expect=202, json={"how": "similar"})
        assert until_done(f"{at}/jobs/label")["result"] == {"images": 3, "found": 5, "with_finds": 2}
    finally:
        training_ai.label_all, training_ai.check_finder = real
    call("DELETE", f"{at}/labels/ai", expect=200)


def test_flight_in_use(survey_id: str):
    """A flight, its field and its farmer's account stay while a job works with its pictures."""
    db = SessionLocal()
    survey = db.get(models.Survey, survey_id)
    go_on = threading.Event()
    job = training_jobs.start("label", "flight", ["training_label"], lambda: go_on.wait(20) and None, "",
                              uses=[results_service.outputs_dir(survey) / "Training" / "North_RGB"])
    ann = survey.field.farm.owner_id
    try:
        for path in (f"/api/surveys/{survey.id}", f"/api/fields/{survey.field_id}"):
            assert "running job" in call("DELETE", path, expect=409).json()["detail"]
        assert "Training OP" in call("POST", f"/api/users/{ann}/delete", expect=409, json={"confirm": "ann@x.org"}).json()["detail"]
    finally:
        go_on.set()
    while job.running:
        time.sleep(0.01)
    call("DELETE", f"/api/surveys/{survey.id}", expect=200)
    db.close()


def test_models(project, where: dict):
    listed = call("GET", "models", expect=200).json()
    assert {m["id"] for m in listed} == set(training_models.CATALOGUE) and {m["state"] for m in listed} == {"missing"}
    asked = []
    real = training_models.download
    training_models.download = asked.append
    try:
        call("POST", "models/sam/download", expect=202)
        call("POST", "models/nothing/download", expect=404)
    finally:
        training_models.download = real
    assert asked == ["sam"]
    call("DELETE", "models/sam/download", expect=204)
    (training_models.folder() / training_models.CATALOGUE["sam"].file).write_bytes(b"half")
    assert next(m for m in call("GET", "models").json() if m["id"] == "sam")["state"] == "damaged"
    call("DELETE", "models/sam", expect=204)
    assert next(m for m in call("GET", "models").json() if m["id"] == "sam")["state"] == "missing"

    (found,) = call("GET", "projects", expect=200).json()
    assert {k: found[k] for k in ("where", "source_id", "group")} == where and found["images"] == len(project.pictures)
    assert call("GET", "learned", expect=200).json() == [] and call("GET", "learned/job", expect=200).json() is None
    wish = {"name": "weeds", "projects": [where], "rounds": 20}
    assert "Download it" in call("POST", "learned", expect=422, json=wish).json()["detail"]
    call("POST", "learned", expect=404, json={**wish, "projects": [{**where, "group": "nothing"}]})
    call("POST", "learned", expect=422, json={**wish, "projects": []})
    real = training_learn.check, training_learn.learn
    training_learn.check, training_learn.learn = lambda name, *_: name, lambda *args: {"name": args[0], "title": args[4][0]}
    try:
        call("POST", "learned", expect=202, json=wish)
        assert until_done("learned/job")["result"] == {"name": "weeds", "title": "North"}
    finally:
        training_learn.check, training_learn.learn = real
    folder = training_models.folder() / "weeds 1"
    folder.mkdir()
    (folder / "best.pt").write_bytes(b"the model")
    (folder / "model.json").write_text(json.dumps({
        "made_at": "2027-01-02T10:00:00+00:00", "classes": ["weed"], "pictures": {"layer": "RGB"}, "sources": [], "images": {}, "shapes": {},
        "own_test": True, "result": {}, "seconds": 5, "base": "YOLO26 nano", "licence": "AGPL-3.0"}))
    assert [m["name"] for m in call("GET", "learned", expect=200).json()] == ["weeds 1"]
    file = call("GET", "learned/weeds 1/download", expect=200)
    assert file.content == b"the model" and "weeds%201.pt" in file.headers["content-disposition"]
    call("GET", "learned/nothing/download", expect=404)
    call("DELETE", "learned/weeds 1", expect=204)
    assert call("GET", "learned", expect=200).json() == [] and not folder.exists()


def main():
    init_db()
    survey_id = people()
    project = cut(orthophoto("North"))
    source_at = "orthophotos/North"
    at = f"{source_at}/groups/{project.group}"
    try:
        test_admins_only()
        test_labels(at, project)
        test_files(at, project)
        test_enhance(at, source_at)
        test_ai(at, source_at, project)
        test_flight_in_use(survey_id)
        test_models(project, {"where": "orthophotos", "source_id": "North", "group": project.group})
        call("DELETE", source_at, expect=200)
        call("GET", source_at, expect=404)
    finally:
        training_jobs.stop_all()  # or a job would go on, and the test never end
    print("training routes: all checks passed")


if __name__ == "__main__":
    main()
