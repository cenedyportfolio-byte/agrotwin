"""Training OP: a model of one's own, trained on the labels of finished pictures
(training_labels). It then labels the other pictures (training_ai.Trained).

    data/models/training/<name>/
        best.pt       the model, for Ultralytics YOLO
        model.json    its classes, the kind of pictures it knows, and how good it is

- It starts from YOLO26n-seg, which has learned to see on everyday photos: some
  dozens of pictures are enough then, and it needs little of the graphics card.
- A part of the pictures is kept back to test it on: whole patches of the field
  (training_labels.split), so it isn't asked about plants it has seen.
- The training runs as a process of its own (this file as a program): it gives
  back all its memory, and can be ended at any time. When a flight's map needs
  the graphics card it makes room, and goes on later where it was.
- A model is used when somebody asks for it on the Annotate page, never for the
  flights' analysis: that has its own (detector_service).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from app.config import BACKEND_DIR
from app.services import gpu, training_ai, training_jobs, training_labels, training_models, training_service
from app.services.storage_service import move, write_atomic
from app.services.training_labels import Project, Shape, yolo_lines
from app.services.training_service import IMAGES, RGB, TrainingProblem

log = logging.getLogger(__name__)

ABOUT, WEIGHTS = "model.json", "best.pt"
STEPS = ["training_dataset", "training_learn", "training_test"]
ROUNDS = (10, 300)  # how often it may look at all pictures
PATIENCE = 30  # rounds without getting better, after which it ends
TEST_PERCENT = 20
FEWEST_PICTURES = 2  # with labels
REPEATED = 4  # how often at most a picture with weeds is shown in a round, when most have none
FEWEST_LOOKS = 100  # pictures in a round: with fewer, each is shown more often, turned and lit differently every time
MOST_AT_ONCE = 16  # pictures
SIDES = (training_ai.LOOK_PX, 640, 416)  # pixels: the parts of the pictures, smaller ones where the plants stand close together
GPU_SHARE = 0.6  # of its free memory: the rest is for clicks on the Annotate page
GPU_PICTURE, GPU_PLANT = 350 * 1024**2, 15 * 1024**2  # bytes it takes in 1024 x 1024 pixels
SMALLEST_PART = 0.05  # of a plant that is cut by the edge of a part: less is not worth a label
KEEP_FREE = 2 * 1024**3  # bytes on the disk the pictures are copied to for the training
LOOK_S = 0.5  # how often the training is asked how far it is
FLIGHT_LOOK_S = 5.0  # and how often, whether a flight's map needs the graphics card


# ---------------------------------------------------------------------------
# the models that were trained here
# ---------------------------------------------------------------------------


def _folder(name: str) -> Path:
    if not name or name != clean_name(name):
        raise TrainingProblem("There is no such model.")
    return training_models.folder() / name


def clean_name(name: str) -> str:
    """The name as a folder can have it on every computer."""
    name = re.sub(r"[^\w \-]", "", name, flags=re.UNICODE)
    return " ".join(name.split())[:40].strip()


def models() -> list[dict]:
    """The newest first."""
    out = []
    for path in training_models.folder().glob(f"*/{ABOUT}"):
        try:
            about = json.loads(path.read_text(encoding="utf-8"))
            size = (path.parent / WEIGHTS).stat().st_size
        except (OSError, ValueError) as exc:
            log.warning("training: %s: %s", path, exc)
            continue
        out.append({**about, "name": path.parent.name, "size_bytes": size})
    return sorted(out, key=lambda m: str(m.get("made_at")), reverse=True)


def model(name: str) -> dict:
    """What model.json says, and `weights`: the file."""
    folder = _folder(name)
    try:
        about = json.loads((folder / ABOUT).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TrainingProblem("There is no such model.") from exc
    if not (folder / WEIGHTS).is_file():
        raise TrainingProblem(f"The file of the model {name} is missing.")
    return {**about, "name": name, "weights": folder / WEIGHTS}


def delete(name: str) -> None:
    folder = _folder(name)
    if not (folder / ABOUT).is_file():
        raise TrainingProblem("There is no such model.")
    training_jobs.check_unused(folder)
    training_ai.free()  # Windows keeps a file that is in use
    (folder / ABOUT).unlink()  # then it is gone for the page, whatever happens to the rest
    shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------------------
# what it learns from
# ---------------------------------------------------------------------------


def kind_of(shown: dict) -> dict:
    """What kind of pictures one of Project.shown() are: the photos, the photos made larger by an AI, a band ..."""
    return {"layer": "RGB" if shown["layer"] in RGB else shown["layer"], "method": shown["method"],
            "scale": shown["scale"], "title": shown["title"]}


def same_kind(shown: dict, wanted: dict) -> bool:
    mine = kind_of(shown)
    return all(mine[k] == wanted.get(k) for k in ("layer", "method", "scale"))


def _set(project: Project, wanted: dict) -> dict:
    found = next((s for s in project.shown() if same_kind(s, wanted)), None)
    if found is None:
        raise TrainingProblem(f"{project.group} has no images of this kind ({wanted.get('title') or wanted['layer']}).")
    return found


def check(name: str, projects: list[Project], wanted: dict, rounds: int) -> str:
    """The name the model gets; a TrainingProblem if it can't be trained."""
    cleaned = clean_name(name)
    if not cleaned:
        raise TrainingProblem("Give the model a name, with letters or numbers in it.")
    there = {p.name.lower() for p in training_models.folder().iterdir()}
    if cleaned.lower() in there:
        raise TrainingProblem(f"There is a model named {cleaned} already. Choose another name.")
    if not ROUNDS[0] <= rounds <= ROUNDS[1]:
        raise TrainingProblem(f"Choose {ROUNDS[0]} to {ROUNDS[1]} rounds.")
    training_models.need("yolo")
    if gpu.cuda_torch() is None:
        raise TrainingProblem("Training needs an NVIDIA graphics card that AgroTwin can use, and there is none on this "
                              "computer. Download the dataset and train on another one.")
    if not projects:
        raise TrainingProblem("Choose the images to learn from.")
    with_labels = 0
    for project in projects:
        _set(project, wanted)
        with_labels += sum(1 for labels in project.all_labels().values() if labels.checked and labels.shapes)
    if with_labels < FEWEST_PICTURES:
        raise TrainingProblem(f"Finish at least {FEWEST_PICTURES} images with labels first (Annotate, then “Done”). "
                              "With 20 or more the model becomes useful.")
    return cleaned


def _gpu_bytes(side: int, crowd: float) -> float:
    """What the training takes for a picture with this many plants per pixel: it keeps a mask for each of them."""
    return (GPU_PICTURE + GPU_PLANT * crowd * side**2) * (side / 1024) ** 2


class _Set:
    """The pictures and labels as YOLO wants them, in a folder that exists only
    for the training. `room`: the bytes it may take on the GPU."""

    def __init__(self, folder: Path, projects: list[Project], wanted: dict, room: float):
        self.folder, self.wanted = folder, wanted
        used = {s.label for p in projects for found in p.all_labels().values() if found.checked for s in found.shapes}
        self.classes = [name for name in dict.fromkeys(c["name"] for p in projects for c in p.classes()) if name in used]
        self._numbers = {name: i for i, name in enumerate(self.classes)}
        self.lists: dict[str, list[tuple[str, bool]]] = {"train": [], "val": []}  # the files, and whether there is a plant in it
        self.pictures, self.shapes = Counter(), Counter()
        self.largest = 0
        self.gsd_cm: float | None = None
        self.sources: list[dict] = []
        todo = []
        for project in projects:
            labels = {name: found for name, found in project.all_labels().items() if found.checked}
            use = [p for p in project.pictures if p.name in labels]
            val = training_labels.split(use, TEST_PERCENT, {name for name, found in labels.items() if found.shapes})
            shown = _set(project, wanted)
            where = project.set_folder(shown["name"])
            self.gsd_cm = self.gsd_cm or training_service._info(where).get("gsd_cm")
            self.sources.append({"group": project.group, "images": len(use)})
            todo += [(project, where, shown["scale"], p.name, labels[p.name].shapes, "val" if p.name in val else "train")
                     for p in use]
        crowd = max((len(shapes) / (project.size * scale) ** 2 for project, _, scale, _, shapes, _ in todo), default=0)
        self._side = next((side for side in SIDES if room >= 4 * _gpu_bytes(side, crowd)), SIDES[-1])
        self.at_once = int(max(1, room / _gpu_bytes(self._side, crowd)))
        for i, (project, where, scale, name, shapes, part) in enumerate(todo, 1):
            self._add(f"{projects.index(project)}_{name}", training_ai._picture(where, name), shapes, scale, part)
            training_jobs.report(i, len(todo), "images")
        # with very few pictures there is nothing to keep back
        self.own_test = any(with_plants for _, with_plants in self.lists["val"])
        self._write_lists()

    def _add(self, name: str, picture: np.ndarray, shapes: tuple[Shape, ...], scale: int, part: str) -> None:
        import cv2

        self.pictures[part] += 1
        self.pictures["without"] += not shapes
        self.shapes[part] += len(shapes)
        height, width = picture.shape[:2]
        for y, h in training_ai.parts(height, self._side):
            for x, w in training_ai.parts(width, self._side):
                piece = picture[y:y + h, x:x + w]
                if not piece.any():
                    continue
                inside = _inside(shapes, scale, x, y, w, h)
                file = f"{name}_{x}_{y}"
                for kind in (IMAGES, "labels"):
                    (self.folder / kind / part).mkdir(parents=True, exist_ok=True)
                to = self.folder / IMAGES / part / f"{file}.jpg"
                done, data = cv2.imencode(".jpg", piece, [cv2.IMWRITE_JPEG_QUALITY, 97])
                if not done:
                    raise TrainingProblem(f"{name} could not be prepared for the training.")
                to.write_bytes(data.tobytes())  # not imwrite: it can't write to every folder name on Windows
                (self.folder / "labels" / part / f"{file}.txt").write_text(yolo_lines(inside, self._numbers, max(w, h)))
                self.lists[part].append((str(to), bool(inside)))
                self.largest = max(self.largest, w, h)

    def _write_lists(self) -> None:
        train = self.lists["train"]
        with_plants = sum(has for _, has in train)
        again = min(REPEATED, max(1, round((len(train) - with_plants) / max(1, with_plants))))
        lines = [f"{file}\n" for file, has in train for _ in range(again if has else 1)]
        lines *= -(-FEWEST_LOOKS // len(lines))
        (self.folder / "train.txt").write_text("".join(lines), encoding="utf-8")
        self.looks = len(lines)
        tested = self.lists["val"] if self.own_test else train
        (self.folder / "val.txt").write_text("".join(f"{file}\n" for file, _ in tested), encoding="utf-8")
        write_atomic(self.folder / "data.yaml", json.dumps({  # JSON is YAML as well
            "train": str(self.folder / "train.txt"), "val": str(self.folder / "val.txt"),
            "names": dict(enumerate(self.classes))}).encode())


def _inside(shapes: tuple[Shape, ...], scale: int, x: int, y: int, w: int, h: int) -> list[Shape]:
    """The shapes in this part of a picture that is `scale` times as large as the one they were drawn on."""
    from shapely.geometry import Polygon, box

    frame, out = box(0, 0, w, h), []
    for s in shapes:
        points = [(px * scale - x, py * scale - y) for px, py in s.points]
        a, b, c, d = (f(v) for f in (min, max) for v in zip(*points))
        if a >= 0 and b >= 0 and c <= w and d <= h:
            out.append(Shape(s.label, s.type, tuple(points)))
            continue
        if c <= 0 or d <= 0 or a >= w or b >= h:
            continue
        whole = Polygon(points).buffer(0)
        cut = whole.intersection(frame)
        for piece in getattr(cut, "geoms", [cut]):
            if piece.geom_type == "Polygon" and piece.area > max(SMALLEST_PART * whole.area, training_ai.SMALLEST_PX):
                out.append(Shape(s.label, "polygon", tuple(piece.exterior.coords[:-1])))
    return out


@contextmanager
def _work_folder(need_bytes: int) -> Iterator[Path]:
    """On the computer's own disk, where there is room: the pictures are read
    in every round, which would be slow on a USB drive."""
    own = tempfile.gettempdir()
    roomy = shutil.disk_usage(own).free > need_bytes + KEEP_FREE
    folder = Path(tempfile.mkdtemp(prefix="agrotwin-learn-", dir=own if roomy else training_models.folder()))
    try:
        if not roomy and shutil.disk_usage(folder).free < need_bytes + KEEP_FREE:
            raise TrainingProblem("There is not enough free space on the disk to train a model.")
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------------------
# the training, as a job
# ---------------------------------------------------------------------------


def learn(name: str, projects: list[Project], wanted: dict, rounds: int, origin: list[str] | None = None) -> dict:
    """Trains a model called `name` (from `check`) on the finished pictures of
    these projects. `origin`: what the projects are called on the page."""
    began = time.monotonic()
    wanted = kind_of(_set(projects[0], wanted))
    size = sum(f.stat().st_size for p in projects
               for f in (p.set_folder(_set(p, wanted)["name"]) / IMAGES).iterdir())
    training_ai.free()
    room = min(GPU_SHARE * gpu.cuda_torch().cuda.mem_get_info()[0], training_jobs.gpu_room(for_long=True))
    with _work_folder(size) as work:
        made = _Set(work, projects, wanted, room)
        training_jobs.next_step()
        found = _in_own_process(work, made, rounds)
        training_jobs.next_step()
        for source, title in zip(made.sources, origin or []):
            source["title"] = title
        about = {
            "name": name, "made_at": datetime.now(UTC).isoformat(timespec="seconds"), "classes": made.classes,
            "pictures": {**wanted, "gsd_cm": made.gsd_cm, "px": made.largest}, "sources": made.sources,
            "images": {"train": made.pictures["train"], "test": made.pictures["val"], "without": made.pictures["without"]},
            "shapes": {"train": made.shapes["train"], "test": made.shapes["val"]},
            "own_test": made.own_test, "result": found, "seconds": round(time.monotonic() - began),
            "base": training_models.CATALOGUE["yolo"].name, "licence": "AGPL-3.0"}
        # complete, or not at all
        folder = training_models.folder() / name
        new = Path(tempfile.mkdtemp(prefix=".new-", dir=folder.parent))
        try:
            shutil.copyfile(work / "run" / "weights" / WEIGHTS, new / WEIGHTS)
            (new / ABOUT).write_text(json.dumps(about, indent=2, ensure_ascii=False), encoding="utf-8")
            new.chmod(0o755)
            move(new, folder)
        finally:
            shutil.rmtree(new, ignore_errors=True)
    log.info("training: model %s, %d rounds, %.0f s", name, found["rounds"], time.monotonic() - began)
    return {"name": name, **found}


def _in_own_process(work: Path, made: _Set, rounds: int) -> dict:
    job = {"base": str(training_models.need("yolo")), "rounds": rounds, "px": made.largest,
           # with few pictures it learns more from many small steps
           "at_once": min(MOST_AT_ONCE, made.at_once, max(2, made.looks // 8))}
    write_atomic(work / "job.json", json.dumps(job).encode())

    def tell(done: float, wait: bool = False) -> None:
        training_jobs.report(done, rounds, said=f"round {min(int(done) + 1, rounds)} of {rounds}", wait=wait)

    done = 0.0
    while True:
        ended = _watch(work, tell, done)
        if ended == "done":
            break
        # a flight's map needs the graphics card: this comes back when that is over
        done = _progress(work).get("rounds", 0.0)
        tell(done, wait=True)
    return json.loads((work / "result.json").read_text(encoding="utf-8"))


def _progress(work: Path) -> dict:
    try:
        return json.loads((work / "progress.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):  # not written yet
        return {}


def _watch(work: Path, tell, done: float) -> str:
    """Lets it run to its end: "done", or until a flight's map needs the GPU: "waiting"."""
    with (work / "log.txt").open("ab") as said:
        # it ends by itself when this program does: then nobody holds its stdin
        process = subprocess.Popen([sys.executable, "-m", "app.services.training_learn", str(work)], cwd=BACKEND_DIR,
                                   stdin=subprocess.PIPE, stdout=said, stderr=subprocess.STDOUT, start_new_session=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        look = time.monotonic() + FLIGHT_LOOK_S
        while process.poll() is None:
            time.sleep(LOOK_S)
            training_jobs.check()
            now = _progress(work)
            tell(max(done, now.get("rounds", 0.0)))
            if time.monotonic() > look:
                look = time.monotonic() + FLIGHT_LOOK_S
                if training_jobs.flight_needs_gpu():
                    return "waiting"
    finally:
        if process.poll() is None:
            _end(process)
        process.stdin.close()
    if process.returncode or not (work / "result.json").is_file():
        raise _failure(work)
    return "done"


def _end(process: subprocess.Popen) -> None:
    """Ends the training at once, with the processes that load its pictures:
    they would stay for seconds, and keep the GPU's memory."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        process.kill()  # should that have failed
        process.wait()
        return
    os.killpg(process.pid, signal.SIGKILL)
    process.wait()
    end = time.monotonic() + 5
    while time.monotonic() < end:
        try:
            os.killpg(process.pid, 0)  # is one of them still there?
        except ProcessLookupError:
            break
        time.sleep(0.02)


def _failure(work: Path) -> TrainingProblem:
    said = (work / "log.txt").read_text(encoding="utf-8", errors="replace").strip()
    log.warning("training: the training ended with an error:\n%s", said[-4000:])
    if "out of memory" in said.lower():
        problem = TrainingProblem("The graphics card has not enough memory free for the training. Close other programs that "
                                  "use it (Ask AI, the 3D view), then try again.")
    else:
        problem = TrainingProblem("The training ended with an error.")
    problem.detail = said[-3000:]
    return problem


# ---------------------------------------------------------------------------
# the process: python -m app.services.training_learn <folder>
# ---------------------------------------------------------------------------


def _end_with_agrotwin() -> None:
    """Waits until nobody holds the other end of this program's input any more."""
    os.read(0, 1)  # not sys.stdin: the processes that load the pictures would wait for ever for its lock
    if os.name != "nt" and os.getpgrp() == os.getpid():
        os.killpg(0, signal.SIGKILL)  # those processes as well
    os._exit(1)


def _main(work: Path) -> None:
    threading.Thread(target=_end_with_agrotwin, daemon=True).start()
    job = json.loads((work / "job.json").read_text(encoding="utf-8"))
    gpu.cuda_torch()  # keeps to the limit of the settings
    from ultralytics import YOLO
    from ultralytics.utils import downloads

    downloads.is_url = lambda *_, **__: False  # it would fetch a font, for drawings nobody asked for
    last = work / "run" / "weights" / "last.pt"
    again = last.is_file()
    learner = YOLO(str(last if again else job["base"]))
    told = 0.0
    seen = Counter()

    def tell(rounds: float) -> None:
        nonlocal told
        if time.monotonic() - told > LOOK_S:
            told = time.monotonic()
            write_atomic(work / "progress.json", json.dumps({"rounds": rounds}).encode())

    def batch_end(trainer) -> None:
        seen[trainer.epoch] += 1
        tell(trainer.epoch + 0.9 * min(1.0, seen[trainer.epoch] / len(trainer.train_loader)))

    learner.add_callback("on_train_batch_end", batch_end)
    learner.add_callback("on_fit_epoch_end", lambda trainer: tell(min(trainer.epoch + 1, job["rounds"])))
    if again:
        learner.train(resume=True)
    else:
        learner.train(
            data=str(work / "data.yaml"), epochs=job["rounds"], patience=PATIENCE, imgsz=-(-job["px"] // 32) * 32, device=0,
            batch=job["at_once"],  # Ultralytics takes half as many when they don't fit
            workers=2 if os.name == "nt" else 4, project=str(work), name="run", exist_ok=True, plots=False, verbose=False,
            seed=0, close_mosaic=min(10, job["rounds"] // 5),
            # a field looks the same from every side, and always from the same height
            flipud=0.5, fliplr=0.5, degrees=45, scale=0.3)
    trainer = learner.trainer
    measured = trainer.validator.metrics
    sure, right, found = 0.25, 0.0, 0.0
    curve = np.asarray(measured.seg.f1_curve)
    if curve.size:
        sure = float(np.asarray(measured.seg.px)[_smooth(curve.mean(axis=0)).argmax()])
        right, found = float(measured.seg.mp), float(measured.seg.mr)
    write_atomic(work / "result.json", json.dumps({
        "precision": round(right, 3), "recall": round(found, 3), "map50": round(float(measured.seg.map50), 3),
        "map": round(float(measured.seg.map), 3), "confidence": round(min(max(sure, 0.05), 0.9), 2),
        "rounds": trainer.epoch + 1}).encode())


def _smooth(values: np.ndarray) -> np.ndarray:
    """As Ultralytics does it before it looks for the best place."""
    wide = max(3, round(len(values) * 0.1) // 2 * 2 + 1)
    return np.convolve(np.pad(values, wide // 2, mode="edge"), np.ones(wide) / wide, mode="valid")


if __name__ == "__main__":
    _main(Path(sys.argv[1]))
