"""Opening Training OP's images in X-AnyLabeling (training_xany), with a small
program in its place:
- it gets the images in their own size, the labels' folder and the classes, and
  nothing of AgroTwin's surroundings
- it is opened once, stays open, and one that ends by itself is said, also later
- on a Linux newer than the program it gets that system's C++ library
- what it changes gets into the classes and the files for YOLO and COCO, and
  what it keeps besides stays in its files
- the program is found where it was installed; on Windows the download installs
  it, and it is started as from the Start menu
- it opens only from a page on the same computer, and only on one with a screen

Run (from backend/):  python -m tests.test_training_xany
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from tests.training_field import SIDE, TMP, cut, orthophoto, raises, weeds_in  # first: it sets AgroTwin's folder

from app.services import training_labels, training_models  # noqa: E402
from app.services import training_xany as xany  # noqa: E402
from app.services.training_labels import Shape  # noqa: E402
from app.services.training_service import TrainingProblem  # noqa: E402

PROGRAM = f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path
Path(r"{TMP}/started.json").write_text(json.dumps([sys.argv[1:], dict(os.environ), os.getcwd()]))
print("cannot open the display", flush=True)
time.sleep(float(os.environ.get("ENDS") or 60))
sys.exit(3)
"""


def started(wait: float = 10) -> tuple[list[str], dict, str]:
    path, end = TMP / "started.json", time.monotonic() + wait
    while time.monotonic() < end:
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            time.sleep(0.02)
    raise AssertionError("the program was not started")


def test_problems(project):
    real = dict(os.environ)
    os.environ.pop("WAYLAND_DISPLAY", None)
    os.environ.pop("DISPLAY", None)
    try:
        assert xany.problem() == (xany.NO_SCREEN if sys.platform == "linux" else xany.MISSING)
        assert "without one" in raises(TrainingProblem, xany.start, project)
        os.environ["DISPLAY"] = ":77"
        assert xany.problem() == xany.MISSING and "AI models" in raises(TrainingProblem, xany.start, project)
        assert not project.folder.exists()  # nothing was begun
    finally:
        os.environ.clear()
        os.environ.update(real)
        os.environ["DISPLAY"] = ":77"


def test_opened(project):
    path = training_models.folder() / training_models.CATALOGUE["xanylabeling"].file
    path.write_text(PROGRAM)
    real = training_models.need, training_models.ready
    training_models.need, training_models.ready = lambda _: path, lambda _: True
    os.environ.update(LD_LIBRARY_PATH="/nowhere", QT_QPA_PLATFORM_PLUGIN_PATH="/opencv", AGROTWIN_JWT_SECRET="secret")
    try:
        assert xany.problem() is None
        xany.start(project)
        (options, surroundings, folder) = started()
        rgb = next(f for f, i in project.sets if f.name.endswith("_RGB"))
        assert options == ["--work-dir", str(training_models.folder() / "xanylabeling"), "--filename", str(rgb / "images"),
                           "--output", str(project.folder / "json"), "--labels", str(project.folder / "classes.txt"),
                           "--nodata", "--autosave", "--no-auto-update-check"]
        newer = xany._newer_cpp()
        assert surroundings.pop("LD_PRELOAD", None) == (str(newer) if newer else None) and surroundings["DISPLAY"] == ":77"
        assert not [k for k in surroundings if k.startswith(("LD_", "QT_", "AGROTWIN", "PYTHON"))]
        assert folder == str(training_models.folder()) and (project.folder / "classes.txt").read_text() == "weed\n" and (project.folder / "json").is_dir()
        now = xany._open[project.folder]
        assert now.poll() is None and "already" in raises(TrainingProblem, xany.start, project)
        if sys.platform != "win32":
            assert os.getsid(now.pid) != os.getsid(0)  # Ctrl+C in AgroTwin's window doesn't end it
        now.send_signal(signal.SIGTERM)
        now.wait(10)
        assert xany.ended(project) is None  # somebody closed it

        os.environ["ENDS"] = "0.1"
        said = raises(TrainingProblem, xany.start, project)
        assert "ended by itself: cannot open the display" in said and "xanylabeling.log" in said
        os.environ["ENDS"] = "1"
        xany.STARTS_WITHIN_S = 0.1
        xany.start(project)
        assert xany.ended(project) is None  # not yet
        xany._open[project.folder].wait(10)
        assert xany.ended(project) == said
        del os.environ["ENDS"]
        xany.start(project)  # once more
        assert xany.ended(project) is None
        xany._open[project.folder].kill()
    finally:
        xany.STARTS_WITHIN_S = 1.5
        training_models.need, training_models.ready = real
        for name in ("ENDS", "LD_LIBRARY_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "AGROTWIN_JWT_SECRET"):
            os.environ.pop(name, None)
        path.unlink()


def test_newer_system():
    """The program for Linux can't use the graphics driver of a newer system without that system's C++ library."""
    here, real = TMP / "lib", xany.Path
    here.mkdir()
    xany.Path = lambda folder, name: here / name if folder == "/usr/lib64" else here / "nothing" / name
    try:
        assert xany._newer_cpp() is None  # somewhere else, or there is none
        for name, newer in (("libstdc++.so.6.0.33", True), ("libstdc++.so.6.0.30", False), ("libstdc++.so.6.0.28", False)):
            (here / name).touch()
            (here / "libstdc++.so.6").unlink(missing_ok=True)
            (here / "libstdc++.so.6").symlink_to(name)
            assert xany._newer_cpp() == (here / "libstdc++.so.6" if newer else None), name
    finally:
        xany.Path = real


def test_found():
    """One that somebody installed, which then uses its own settings."""
    here = TMP / "bin"
    here.mkdir()
    (here / "xanylabeling").write_text(PROGRAM)
    (here / "xanylabeling").chmod(0o755)
    before = os.environ["PATH"]
    os.environ["PATH"] = f"{here}{os.pathsep}{before}"
    try:
        assert xany.problem() is None and xany._program() == [str(here / "xanylabeling")]
    finally:
        os.environ["PATH"] = before


def test_windows(project):
    """There the download is an installer: it runs once, without questions."""
    local = TMP / "AppData" / "Local"
    there = local / "Programs" / "X-AnyLabeling" / "X-AnyLabeling.exe"
    ran = []

    def run(command, **_):
        ran.append(command)
        there.parent.mkdir(parents=True)
        there.write_bytes(b"MZ")

    def no_key(*_):
        raise FileNotFoundError

    def begin(command, **how):
        ran.append((command, how))
        return SimpleNamespace(poll=lambda: ends)

    real = xany.sys, xany.subprocess, training_models.need, os.environ.get("LOCALAPPDATA")
    sys.modules["winreg"] = SimpleNamespace(OpenKey=no_key, HKEY_CURRENT_USER=1, HKEY_LOCAL_MACHINE=2, QueryValueEx=None)
    xany.sys, xany.subprocess = SimpleNamespace(platform="win32"), SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError)
    training_models.need = lambda _: Path("C:/setup.exe")
    os.environ["LOCALAPPDATA"] = str(local)
    try:
        assert xany.problem() == xany.MISSING and xany._program() == [str(there)] == xany._program() and xany.problem() is None
        assert ran == [["C:/setup.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]]
        ends, windows = None, {"DETACHED_PROCESS": 8, "CREATE_NEW_PROCESS_GROUP": 512}
        xany.subprocess = SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError, Popen=begin, **windows)
        os.environ["AGROTWIN_JWT_SECRET"] = "secret"
        xany.start(project)
        command, how = ran.pop()
        assert command[:2] == [str(there), "--filename"] and command[3:5] == ["--output", str(project.folder / "json")]
        # no place for its messages: with one it would stop at the first letter Windows' set lacks
        assert set(how) == {"cwd", "env", "creationflags"} and how["creationflags"] == 520 and how["cwd"] == training_models.folder()
        assert "AGROTWIN_JWT_SECRET" not in how["env"] and "already" in raises(TrainingProblem, xany.start, project)
        del xany._open[project.folder]
        ends = 1
        assert "Start menu" in raises(TrainingProblem, xany.start, project)
        del xany._open[project.folder]
        shutil.rmtree(local)

        def refuses(*_, **__):
            raise subprocess.CalledProcessError(5, "setup")

        xany.subprocess.run = refuses
        assert "could not be installed" in raises(TrainingProblem, xany._program)
    finally:
        xany.sys, xany.subprocess, training_models.need = real[:3]
        del sys.modules["winreg"]
        os.environ.pop("AGROTWIN_JWT_SECRET", None)
        os.environ.pop("LOCALAPPDATA") if real[3] is None else os.environ.update(LOCALAPPDATA=real[3])


def test_round_trip(project):
    """Labels drawn here, changed there, and read here again."""
    picture = next(p for p in project.pictures if len(weeds_in(p)) == 1)
    other = next(p for p in project.pictures if p is not picture)
    project.save(picture.name, weeds_in(picture), checked=True)
    training_labels.write_now(project)
    path, yolo = project.folder / "json" / f"{picture.name}.json", project.folder / "yolo" / f"{picture.name}.txt"
    before = yolo.read_text()

    said = json.loads(path.read_text())  # as X-AnyLabeling writes it
    said["shapes"].append({**said["shapes"][0], "label": "grass", "shape_type": "rectangle", "points": [[10, 10], [40, 10], [40, 50], [10, 50]],
                           "attributes": {"height": "tall"}})
    said |= {"flags": {"blurred": True}, "image_tags": ["north"], "description": "near the road"}
    time.sleep(0.02)
    path.write_text(json.dumps(said, indent=2))
    (project.folder / "json" / f"{other.name}.json").write_text(json.dumps({**said, "shapes": [], "checked": "failed", "imagePath": "x.jpg"}))

    over = project.overview()
    assert [(c["name"], c["shapes"]) for c in over["classes"]] == [("weed", 1), ("grass", 1)]
    assert yolo.read_text().startswith(before) and yolo.read_text().splitlines()[1].startswith("1 ")
    assert (project.folder / "classes.txt").read_text() == "weed\ngrass\n"
    training_labels.write_now(project)
    coco = json.loads((project.folder / "coco.json").read_text())
    assert len(coco["annotations"]) == 2 and [c["name"] for c in coco["categories"]] == ["weed", "grass"]
    assert not (project.folder / "yolo" / f"{other.name}.txt").exists()
    stamp = yolo.stat().st_mtime_ns
    project.overview()
    assert yolo.stat().st_mtime_ns == stamp  # written only when it is needed

    now = project.labels(picture.name)  # and a label more here
    project.save(picture.name, [*now.shapes, Shape("weed", "rectangle", ((200, 200), (230, 200), (230, 230), (200, 230)))], True, now.revision)
    kept = json.loads(path.read_text())
    assert (kept["flags"], kept["image_tags"], kept["description"], kept["checked"]) == ({"blurred": True}, ["north"], "near the road", True)
    assert len(kept["shapes"]) == 3 and kept["shapes"][1]["attributes"] == {"height": "tall"} and kept["imageWidth"] == SIDE

    path = project.folder / "json" / f"{other.name}.json"
    assert not project.labels(other.name).checked
    project.save(other.name, [], False)
    assert json.loads(path.read_text())["checked"] == "failed"  # stays until somebody finishes it
    project.save(other.name, [], True)
    assert json.loads(path.read_text())["checked"] is True and project.labels(other.name).more == {
        "flags": {"blurred": True}, "image_tags": ["north"], "description": "near the road"}

    time.sleep(0.02)  # there somebody takes "checked" away
    path.write_text(json.dumps({**json.loads(path.read_text()), "checked": False}))
    training_labels.own_files(project)
    assert not (project.folder / "yolo" / f"{other.name}.txt").exists()


def test_routes(project):
    from fastapi.testclient import TestClient

    from app import auth, models
    from app.database import SessionLocal
    from app.main import app

    db = SessionLocal()
    user = models.User(email="lin@x.org", password_hash="x", role="admin")
    db.add(user)
    db.flush()
    web = TestClient(app, headers={"Authorization": f"Bearer {auth.create_session(db, user)}"})
    db.commit()
    db.close()
    address = f"/api/training/orthophotos/xany/groups/{project.group}/labels/x-anylabeling"
    for host, here in (("localhost:3000", True), ("127.0.0.1:3055", True), ("[::1]:3000", True), ("192.168.0.7:3000", False), ("farm.example.com", False)):
        found = web.get(address, headers={"X-Forwarded-Host": host})
        assert found.status_code == 200 and found.json() == {"here": here, "problem": xany.MISSING, "missing": True, "ended": None}, (host, found.text)
    real, opened = xany.start, []
    xany.start = opened.append
    try:
        assert web.post(address, headers={"X-Forwarded-Host": "farm.example.com"}).status_code == 422 and not opened
        assert web.post(address, headers={"X-Forwarded-Host": "localhost:3000"}).status_code == 204
        assert [p.group for p in opened] == [project.group]
    finally:
        xany.start = real
    assert web.post(address, headers={"X-Forwarded-Host": "localhost:3000"}).status_code == 409


def main():
    project = cut(orthophoto("xany"))
    test_problems(project)
    test_opened(project)
    test_newer_system()
    test_found()
    test_windows(project)
    test_round_trip(project)
    test_routes(project)
    print("training x-anylabeling: all checks passed")


if __name__ == "__main__":
    xany.STARTS_WITHIN_S = 1.5
    main()
