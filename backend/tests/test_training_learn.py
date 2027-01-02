"""Training OP's own models (training_learn), with a small program in the place
of the training itself:
- it learns from the finished pictures only, and every label lies on its plant,
  also in enlarged pictures and in the parts that large ones are cut into
- a part of the pictures is kept back for the test
- a flight's map goes first, and the training goes on where it was
- stopped, broken or done: no process and no work folder is left
- the training ends when AgroTwin does
- the model that comes out says what it knows, can be used and deleted

Run (from backend/):  python -m tests.test_training_learn
"""

import functools
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.training_field import GSD, SIDE, TMP, cut, orthophoto, raises, weeds_in  # first: it sets AgroTwin's folder

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from shapely.geometry import Polygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from app.services import gpu, training_ai, training_enhance, training_jobs, training_models  # noqa: E402
from app.services import training_learn as learn  # noqa: E402
from app.services.training_labels import Project, Shape  # noqa: E402
from app.services.training_service import TrainingProblem  # noqa: E402

PHOTOS = {"layer": "RGB", "method": None, "scale": 1}
ROOM = 4 * 1024**3
WORK = TMP / "work"  # where the training's folders are made
SAID = TMP / "said.txt"  # a line for each start of the program: its process, the round it began with, and a helper's process

PROGRAM = TMP / "trainer.py"
PROGRAM.write_text('''
import atexit, json, os, subprocess, sys, time
from pathlib import Path
helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"]); atexit.register(helper.kill)
work = Path(sys.argv[1]); job = json.loads((work / "job.json").read_text())
weights = work / "run" / "weights"; weights.mkdir(parents=True, exist_ok=True)
last = weights / "last.pt"; begin = int(last.read_text()) if last.is_file() else 0
with open(os.environ["SAID"], "a") as f: f.write(f"{os.getpid()} {begin} {helper.pid}\\n")
how = os.environ["HOW"]
for i in range(begin, 10**6 if how == "endless" else job["rounds"]):
    if how in ("broken", "memory") and i == 2:
        sys.exit("torch.OutOfMemoryError: CUDA out of memory" if how == "memory" else "ValueError: something else")
    time.sleep(0.02); last.write_text(str(i + 1))
    new = work / "new.json"; new.write_text(json.dumps({"rounds": i + 1})); os.replace(new, work / "progress.json")
(weights / "best.pt").write_bytes(b"what it learned")
(work / "result.json").write_text(json.dumps({"precision": 0.5, "recall": 0.6, "map50": 0.55, "map": 0.3, "confidence": 0.4, "rounds": job["rounds"]}))
''')


class Card:
    class cuda:
        @staticmethod
        def mem_get_info():
            return ROOM, 6 * 1024**3


def stand_ins() -> None:
    (TMP / "base.pt").write_bytes(b"-")
    training_models.need = lambda _: TMP / "base.pt"
    gpu.cuda_torch, gpu.release_gpu_memory = lambda: Card, lambda: None
    training_jobs.flight_on_gpu = lambda: None
    learn.LOOK_S, learn.FLIGHT_LOOK_S, training_jobs.LOOK_EVERY_S = 0.01, 0.05, 0.02
    real = subprocess.Popen

    def popen(args, **more):
        ours = "app.services.training_learn" in args
        return real([sys.executable, str(PROGRAM), args[-1]] if ours else args, **more)

    subprocess.Popen = popen
    WORK.mkdir()
    tempfile.tempdir = str(WORK)
    os.environ["SAID"] = str(SAID)


def label(project: Project) -> list[str]:
    """What a person did: all but three pictures are finished."""
    left = []
    for p in project.pictures:
        weeds = weeds_in(p)
        done = not weeds or len(left) >= 3
        project.save(p.name, weeds, done)
        if not done:
            left.append(p.name)
    return left


def read(folder: Path, file: str) -> list[tuple[int, Polygon]]:
    """The labels of a picture as YOLO reads them, in its pixels."""
    path = Path(file)
    height, width = cv2.imread(str(path)).shape[:2]
    out = []
    for line in (folder / "labels" / path.parent.name / f"{path.stem}.txt").read_text().splitlines():
        number, *values = line.split()
        values = np.array(values, float)
        assert ((values >= 0) & (values <= 1)).all()
        out.append((int(number), Polygon(values.reshape(-1, 2) * (width, height)).buffer(0)))
    return out


def test_pictures(project: Project, open_ones: list[str]):
    project.set_classes([{"name": "grass", "color": "#00ff00"}, {"name": "weed", "color": "#ff0000", "was": "weed"}])
    made = learn._Set(TMP / "a", [project], PHOTOS, ROOM)
    assert made.classes == ["weed"]  # grass was never drawn
    finished = [p for p in project.pictures if p.name not in open_ones]
    assert made.pictures["train"] + made.pictures["val"] == len(finished) and made.pictures["val"] >= 0.15 * len(finished)
    assert made.pictures["without"] == sum(not weeds_in(p) for p in finished) and made.own_test and made.gsd_cm == GSD * 100
    data = json.loads((made.folder / "data.yaml").read_text())
    assert data["names"] == {"0": "weed"}
    train, test = ((made.folder / f"{part}.txt").read_text().splitlines() for part in ("train", "val"))
    assert not set(train) & set(test) and len(train) >= learn.FEWEST_LOOKS and len(set(train)) == made.pictures["train"]
    at = {p.name: p for p in finished}
    for file in {*train, *test}:
        assert cv2.imread(file).shape == (SIDE, SIDE, 3)
        name = Path(file).stem.split("_", 1)[1].removesuffix("_0_0")
        there, wanted = read(made.folder, file), weeds_in(at[name])
        assert [n for n, _ in there] == [0] * len(wanted)
        assert all(got.symmetric_difference(Polygon(s.points)).area < 2 for (_, got), s in zip(there, wanted)), name
    project.set_classes([{"name": "weed", "color": "#ff2bd6", "was": "weed"}])
    made.lists["train"] = [(f"{i}.jpg", i == 0) for i in range(10)]  # weeds are rare: that picture is shown more often
    made._write_lists()
    shown = Counter((made.folder / "train.txt").read_text().splitlines())
    assert shown["0.jpg"] == learn.REPEATED * shown["1.jpg"] and made.looks == sum(shown.values()) >= learn.FEWEST_LOOKS


def test_parts(project: Project):
    """Pictures of four times the size, on a card with little room: in small parts, and no weed is lost."""
    made = learn._Set(TMP / "b", [project], {"layer": "RGB", "method": "bicubic", "scale": 4}, 10**8)
    assert made._side == learn.SIDES[-1] and made.largest <= 1.25 * learn.SIDES[-1] and made.at_once == 1
    at = {p.name: p for p in project.pictures}
    found: dict[str, list[Polygon]] = {}
    for file, _ in made.lists["train"] + made.lists["val"]:
        name, x, y = Path(file).stem.split("_", 1)[1].rsplit("_", 2)
        for _, shape in read(made.folder, file):
            moved = Polygon([(a + int(x), b + int(y)) for a, b in shape.exterior.coords]) if shape.geom_type == "Polygon" else shape
            found.setdefault(name, []).append(moved)
    for name, shapes in found.items():
        wanted = unary_union([Polygon([(4 * x, 4 * y) for x, y in s.points]) for s in weeds_in(at[name])])
        together = unary_union(shapes)
        assert together.intersection(wanted).area / together.union(wanted).area > 0.97, name
    assert len(found) == sum(bool(weeds_in(at[name])) for name in at if project.labels(name).checked)

    square = Shape("weed", "polygon", ((90, 90), (110, 90), (110, 110), (90, 110)))
    (cut_off,) = learn._inside((square,), 1, 0, 0, 100, 100)
    assert Polygon(cut_off.points).equals(box(90, 90, 100, 100))
    assert learn._inside((square,), 1, 0, 0, 92, 92) == []  # a hundredth of it
    (whole,) = learn._inside((square,), 2, 170, 170, 100, 100)
    assert whole.points == ((10, 10), (50, 10), (50, 50), (10, 50))


def test_few(project: Project):
    """Two pictures: nothing can be kept back, and that is said."""
    before = {name: labels for name, labels in project.all_labels().items() if labels.checked}
    some = [name for name, labels in before.items() if labels.shapes][:1]
    for name, labels in before.items():
        if name not in some:
            project.save(name, labels.shapes, False)
    made = learn._Set(TMP / "c", [project], PHOTOS, ROOM)
    assert not made.own_test and made.pictures["train"] == 1 and (TMP / "c" / "val.txt").read_text()
    for name, labels in before.items():
        project.save(name, labels.shapes, True)


def test_check(project: Project):
    def refuses(name="weeds", projects=(project,), wanted=PHOTOS, rounds=20) -> str:
        return raises(TrainingProblem, learn.check, name, list(projects), wanted, rounds)

    assert learn.check("  weeds: 60/ft  ", [project], PHOTOS, 20) == "weeds 60ft"
    assert "Give the model a name" in refuses("../..") and "10 to 300 rounds" in refuses(rounds=5)
    assert "no images of this kind" in refuses(wanted={"layer": "RGB", "method": "localsr", "scale": 2})
    assert "Choose the images" in refuses(projects=())
    (training_models.folder() / "Weeds").mkdir()
    assert "already" in refuses() and (training_models.folder() / "Weeds").rmdir() is None
    gpu.cuda_torch = lambda: None
    assert "NVIDIA graphics card" in refuses()
    gpu.cuda_torch = lambda: Card
    real = learn.FEWEST_PICTURES
    learn.FEWEST_PICTURES = 99
    assert "Finish at least" in refuses()
    learn.FEWEST_PICTURES = real
    for name in ("../base", "", "a/b", ".."):
        assert "no such model" in raises(TrainingProblem, learn.model, name)


def start(name: str, project: Project, how: str, rounds: int = 20) -> training_jobs.Job:
    os.environ["HOW"] = how
    SAID.write_text("")
    return training_jobs.start(*("learn", "model"), learn.STEPS, functools.partial(
        learn.learn, name, [project], PHOTOS, rounds, ["North, June"]), "The model could not be trained.", needs_gpu=True)


def until(what, seconds: float = 20) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.01)


def at_round(job: training_jobs.Job) -> int:
    said = re.search(r"round (\d+) of", (job.to_dict()["progress"] or {}).get("detail") or "")
    return int(said[1]) if said else 0


def running() -> list[int]:
    """The processes of the training, with those that help it."""
    said = [line.split() for line in SAID.read_text().splitlines()]
    return [int(number) for line in said for number in (line[0], line[2]) if alive(int(number))]


def alive(process: int) -> bool:
    try:
        os.kill(process, 0)
        return True
    except OSError:
        return False


def nothing_left() -> bool:
    return not running() and not list(WORK.iterdir()) and not list(training_models.folder().glob(".new-*"))


def test_trained(project: Project):
    needs: list[str | None] = [None]
    training_jobs.flight_on_gpu = lambda: needs[0]
    job = start("weeds", project, "good", 60)
    until(lambda: at_round(job) >= 10)
    needs[0] = "the field map of flight A needs the graphics card"
    until(lambda: "Waiting: the field map of flight A" in job.to_dict()["progress"]["detail"])
    assert not running()  # the card is free for the flight
    needs[0] = None
    until(lambda: not job.running)
    now = job.to_dict()
    assert now["status"] == "COMPLETED" and now["result"] == {
        "name": "weeds", "precision": 0.5, "recall": 0.6, "map50": 0.55, "map": 0.3, "confidence": 0.4, "rounds": 60}
    first, second = (int(line.split()[1]) for line in SAID.read_text().splitlines())
    assert first == 0 and second > 5  # it went on where it was
    training_jobs.flight_on_gpu = lambda: None

    (listed,), about = learn.models(), learn.model("weeds")
    assert about["weights"].read_bytes() == b"what it learned" and listed["size_bytes"] == 15
    assert about["classes"] == ["weed"] and about["pictures"] == {**PHOTOS, "title": about["pictures"]["title"], "gsd_cm": GSD * 100, "px": SIDE}
    assert about["sources"] == [{"group": project.group, "images": about["images"]["train"] + about["images"]["test"], "title": "North, June"}]
    assert about["licence"] == "AGPL-3.0" and about["own_test"] and about["result"]["confidence"] == 0.4
    assert sorted(p.name for p in about["weights"].parent.iterdir()) == ["best.pt", "model.json"] and nothing_left()
    assert training_ai.Trained(project, "weeds").labels == ["weed"]
    assert "already" in raises(TrainingProblem, learn.check, "WEEDS", [project], PHOTOS, 20)
    learn.delete("weeds")
    assert learn.models() == [] and "no such model" in raises(TrainingProblem, learn.delete, "weeds")


def test_ended(project: Project):
    for how, says in (("broken", "ended with an error"), ("memory", "not enough memory free")):
        job = start("weeds", project, how)
        until(lambda: not job.running)
        now = job.to_dict()
        assert now["status"] == "FAILED" and says in now["error_message"] and "Error" in now["error_detail"]
        assert nothing_left() and learn.models() == []
    job = start("weeds", project, "endless")
    until(lambda: at_round(job) == 20)
    assert training_jobs.stop(job.record.id)
    until(lambda: training_jobs.latest("learn", "model") is None)
    until(nothing_left)
    assert learn.models() == []


def test_alone():
    """AgroTwin was ended, so nobody holds the other end of the program's input: it must not go on."""
    code = ("import subprocess, sys, time; from pathlib import Path; from app.services import gpu, training_learn as learn; "
            "helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)']); "
            "gpu.cuda_torch = lambda: (print(helper.pid, flush=True), time.sleep(60)); learn._main(Path(sys.argv[1]))")
    folder = TMP / "alone"
    folder.mkdir()
    (folder / "job.json").write_text("{}")
    program = subprocess.Popen([sys.executable, "-c", code, str(folder)], cwd=learn.BACKEND_DIR, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, start_new_session=True)
    helper = int(program.stdout.readline())
    assert alive(helper) and program.poll() is None
    program.stdin.close()
    assert program.wait(10) != 0
    until(lambda: not alive(helper), 5)


def main():
    project = cut(orthophoto("North", nir=False))
    training_enhance.make(project.root, project.group, "bicubic", 4)
    project = Project(project.root, project.group)
    stand_ins()
    alone = ThreadPoolExecutor().submit(test_alone)  # it takes two seconds to begin
    open_ones = label(project)
    try:
        test_pictures(project, open_ones)
        test_parts(project)
        test_few(project)
        test_check(project)
        test_trained(project)
        test_ended(project)
        alone.result()
    finally:
        training_jobs.stop_all()  # or a job would go on, and the test never end
    print("training learn: all checks passed")


if __name__ == "__main__":
    main()
