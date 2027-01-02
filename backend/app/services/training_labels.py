"""Training OP: the labels of the cut pictures, which say what is where in them.

    <the sets>/<orthophoto>_Labels/
        json/<orthophoto>_r003_c005.json   of each picture somebody or the AI worked on: polygons and boxes in its pixels,
                                           as X-AnyLabeling (and LabelMe) keeps them
        yolo/<orthophoto>_r003_c005.txt    of the finished pictures, for YOLO: the class and the corners
        coco.json                          of the finished pictures, in one file as COCO has it
        classes.txt                        the classes, one per line: the first is number 0
        project.json                       which pictures these labels belong to, and the classes' colours

- All sets with the same squares (photos, enlarged photos, bands, indices) share
  these labels: a picture shows the same ground under the same name in all.
  The coordinates are those of the picture as it was cut; for a larger one they
  are multiplied.
- A picture is finished when a person says so, also when there is nothing in
  it. What the AI drew waits until then, and does not get into YOLO and COCO:
  neither does a picture nobody looked at, which would teach a model that there
  are no weeds in it.
- The JSON files are what counts; the others are written from them. They can be
  edited in X-AnyLabeling meanwhile (training_xany opens it with them), and
  `catch_up` brings the other files up to date. What AgroTwin doesn't know in
  them (circles, attributes, tags) stays as it is.
- The labels stay when the pictures are deleted, and belong to them again when
  the same are cut again.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import threading
import zipfile
from collections import Counter
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path, PurePosixPath

import numpy as np

from app.services import crop_service, training_service
from app.services.storage_service import write_atomic
from app.services.training_service import IMAGES, LABELS, LABELS_INFO, RGB, TABLE, TrainingProblem

log = logging.getLogger(__name__)

JSON, YOLO, COCO, CLASSES, README = "json", "yolo", "coco.json", "classes.txt", "README.txt"
VERSION = "4.0.0"  # of the JSON files' form, which X-AnyLabeling names after itself
OPEN, STARTED, CHECK, DONE = "open", "started", "check", "done"
STATES = (OPEN, STARTED, CHECK, DONE)
FIRST_CLASS = "weed"
# seen on green leaves, brown soil and yellow straw alike
COLOURS = ("#ff2bd6", "#00e5ff", "#ffe600", "#ff7a00", "#4d7cff", "#ff3b30", "#ffffff", "#b28dff", "#00ffa8", "#8a4b00")
POLYGONS = ("polygon", "rotation", "quadrilateral")  # X-AnyLabeling's kinds that are shown as a polygon
MOST_SHAPES, MOST_POINTS = 5000, 5000  # of a picture, of a shape
SMALLEST_PX = 1.0  # the area of a shape in square pixels
COCO_AFTER_S = 5.0  # coco.json is written when nothing was changed for so long
IMPORT_BYTES = 500 * 1024**2


class Changed(Exception):
    """Somebody else, or the AI, changed the picture's labels meanwhile."""


@dataclass(frozen=True)
class Shape:
    label: str
    type: str  # polygon | rectangle (then with its four corners)
    points: tuple[tuple[float, float], ...]
    ai: bool = False  # drawn by a model; a person has not changed it
    score: float | None = None  # how sure the model was
    more: dict = field(default_factory=dict, compare=False)  # what other programs keep with it

    @property
    def area(self) -> float:
        return area(self.points)

    @property
    def box(self) -> tuple[float, float, float, float]:
        x, y = zip(*self.points)
        return min(x), min(y), max(x), max(y)


@dataclass(frozen=True)
class Labels:
    """Of one picture."""

    shapes: tuple[Shape, ...] = ()
    checked: bool = False  # a person says it is finished
    others: tuple[dict, ...] = ()  # of kinds AgroTwin does not show
    revision: str = ""  # of the file; "" when there is none
    broken: bool = False  # there is a file, but it can't be read: nothing is written over it
    more: dict = field(default_factory=dict, compare=False)  # what other programs keep of the whole picture

    @property
    def state(self) -> str:
        return DONE if self.checked else CHECK if any(s.ai for s in self.shapes) else STARTED if self.shapes else OPEN


@dataclass(frozen=True)
class Picture:
    name: str  # without the file type
    row: int
    column: int
    x: int  # its top left corner in the map
    y: int


def area(points: Iterable[tuple[float, float]]) -> float:
    x, y = np.asarray(points, float).T
    return float(abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2)


# ---------------------------------------------------------------------------
# which pictures there are
# ---------------------------------------------------------------------------


class Project:
    """The pictures of one group (training_service: the sets with the same squares) and their labels."""

    def __init__(self, root: Path, group: str):
        self.root, self.group = root, group
        self.sets = [(folder, info) for folder in training_service.folders(root)
                     if (info := training_service._info(folder)) and training_service.group_of(folder, info) == group]
        base = next(((folder, info) for folder, info in self.sets if not info.get("enhanced")), None)
        if base is None:
            raise LookupError("There are no such images.")
        self.info = base[1]
        self.size: int = self.info["options"]["tile_px"]
        table = base[0] / TABLE
        self.pictures: tuple[Picture, ...] = _pictures(str(table), table.stat().st_mtime_ns)
        self.folder = root / f"{group}_{LABELS}"

    def picture(self, name: str) -> Picture:
        found = next((p for p in self.pictures if p.name == name), None)
        if found is None:
            raise LookupError("There is no such image.")
        return found

    def shown(self) -> list[dict]:
        """One set for each map the pictures can be looked at in, the photos first."""
        best: dict[tuple, dict] = {}
        for folder, info in self.sets:
            options, enhanced = info["options"], info.get("enhanced") or {"method": None, "scale": 1}
            key = (options["layer"], enhanced["method"], enhanced["scale"])
            found = {"name": folder.name, "layer": options["layer"], "format": options["format"],
                     "method": enhanced["method"], "scale": enhanced["scale"], "made_at": info["made_at"],
                     "title": _title(options["layer"], enhanced["method"], enhanced["scale"])}
            if key not in best or ("jpg", "png", "tif").index(options["format"]) < \
                    ("jpg", "png", "tif").index(best[key]["format"]):
                best[key] = found
        return sorted(best.values(), key=lambda s: (s["layer"] not in RGB, s["scale"], *training_service.layer_place(s["layer"])))

    def set_folder(self, name: str) -> Path:
        folder = next((folder for folder, _ in self.sets if folder.name == name), None)
        if folder is None:
            raise TrainingProblem("There is no such set of images.")
        return folder

    def photos(self) -> Path | None:
        """The set the AI looks at: the colour photos, or what there is instead."""
        from app.services import training_enhance

        return training_enhance.photos(self.root, self.group) or next(
            (self.set_folder(s["name"]) for s in self.shown() if s["scale"] == 1), None)

    # ── the labels ──

    def _file(self, name: str) -> Path:
        return self.folder / JSON / f"{name}.json"

    def labels(self, name: str) -> Labels:
        return _labels_in(self._file(name), self.size)

    def readable(self, name: str) -> Labels:
        """The labels for somebody who will change them."""
        labels = self.labels(name)
        if labels.broken:
            raise TrainingProblem(f"The labels of {name} can't be read. Try again. If it stays like that, repair this file or move "
                                  f"it away: {self._file(name)}")
        return labels

    def all_labels(self) -> dict[str, Labels]:
        """Of every picture, in their order."""
        here = self.folder / JSON
        there = _files(here)
        return {p.name: _labels_in(here / file, self.size, there[file]) if (file := f"{p.name}.json") in there else Labels()
                for p in self.pictures}

    def save(self, name: str, shapes: Iterable[Shape], checked: bool, revision: str | None = None) -> Labels:
        """Writes the labels of one picture. With `revision`: only if they are
        still the ones that were read then; Changed when they are not."""
        self.picture(name)
        with _lock(self.folder):
            now = self.readable(name)
            if revision is not None and revision != now.revision:
                raise Changed
            return self._write(name, Labels(tuple(self._fit(shapes)), checked, now.others, more=now.more))

    def _fit(self, shapes: Iterable[Shape]) -> list[Shape]:
        """The shapes inside the picture; what has no area is left out."""
        out = []
        for shape in shapes:
            points = tuple((round(min(max(x, 0), self.size), 2), round(min(max(y, 0), self.size), 2)) for x, y in shape.points)
            if 3 <= len(points) <= MOST_POINTS and shape.label.strip() and area(points) >= SMALLEST_PX:
                out.append(replace(shape, label=_class_name(shape.label), points=points))
        if len(out) > MOST_SHAPES:
            raise TrainingProblem(f"An image can have {MOST_SHAPES:,} labels at most.")
        return out

    def _write(self, name: str, labels: Labels) -> Labels:
        self.begin()
        path = self._file(name)
        if labels.shapes or labels.checked or labels.others or labels.more:
            write_atomic(path, json.dumps(self._as_json(name, labels), indent=1, ensure_ascii=False).encode())
        else:
            path.unlink(missing_ok=True)
        missing = [s.label for s in labels.shapes if s.label not in {c["name"] for c in self.classes()}]
        if missing:
            self._set_classes([*self.classes(), *_new_classes(self.classes(), missing)])
        self._write_yolo(name, labels)
        _write_coco_later(self)
        return self.labels(name)

    def _write_yolo(self, name: str, labels: Labels) -> None:
        if labels.broken:
            return
        path = self.folder / YOLO / f"{name}.txt"
        if labels.checked:
            write_atomic(path, yolo_lines(labels.shapes, self._numbers(), self.size).encode())
        else:
            path.unlink(missing_ok=True)

    def _as_json(self, name: str, labels: Labels) -> dict:
        folder = next((f for f, i in self.sets if i["options"]["layer"] in RGB and i["options"]["format"] == "jpg"
                       and not i.get("enhanced")), self.sets[0][0])
        form = training_service._info(folder)["options"]["format"]
        return {
            "version": VERSION, "flags": {}, "description": "", **labels.more,
            "checked": labels.checked or labels.more.get("checked", False),
            "shapes": [*map(_shape_json, labels.shapes), *labels.others],
            # from the json folder to the picture, so that X-AnyLabeling finds it
            "imagePath": f"../../{folder.name}/{IMAGES}/{name}.{form}", "imageData": None,
            "imageHeight": self.size, "imageWidth": self.size}

    def begin(self) -> None:
        """Makes the folder, when this is the first label."""
        if (self.folder / LABELS_INFO).is_file():
            return
        for name in (JSON, YOLO):
            (self.folder / name).mkdir(parents=True, exist_ok=True)
        self._set_classes([{"name": FIRST_CLASS, "color": COLOURS[0]}])
        write_atomic(self.folder / README, _ABOUT.encode())

    # ── the classes ──

    def classes(self) -> list[dict]:
        """[{name, color}], in the order that gives them their numbers."""
        try:
            kept = json.loads((self.folder / LABELS_INFO).read_text(encoding="utf-8"))["classes"]
            return [{"name": str(c["name"]), "color": str(c["color"])} for c in kept]
        except FileNotFoundError:
            return [{"name": FIRST_CLASS, "color": COLOURS[0]}]
        except (OSError, ValueError, LookupError, TypeError) as exc:  # edited by hand
            log.warning("training: %s cannot be read: %s", self.folder / LABELS_INFO, exc)
            try:
                names = (self.folder / CLASSES).read_text(encoding="utf-8").split("\n")
            except OSError:
                names = [FIRST_CLASS]
            return _new_classes([], [n.strip() for n in names if n.strip()])

    def _numbers(self) -> dict[str, int]:
        return {c["name"]: i for i, c in enumerate(self.classes())}

    def _set_classes(self, classes: list[dict]) -> None:
        write_atomic(self.folder / LABELS_INFO, json.dumps({
            "group": self.group, "pieces": self.info.get("pieces"), "image_px": self.size, "classes": classes,
        }, indent=2, ensure_ascii=False).encode())
        write_atomic(self.folder / CLASSES, "".join(f"{c['name']}\n" for c in classes).encode())

    def set_classes(self, wanted: list[dict]) -> None:
        """`wanted`: [{name, color, was}] - `was`: its name until now, None for
        a new one. A class that is left out must not be in use."""
        names = [_class_name(c["name"]) for c in wanted]
        if not names:
            raise TrainingProblem("There must be one class at least.")
        if len({n.lower() for n in names}) < len(names):
            raise TrainingProblem("Two classes have the same name.")
        if any(not re.fullmatch(r"#[0-9a-f]{6}", c["color"].lower()) for c in wanted):
            raise TrainingProblem("A colour must look like #ff2bd6.")
        with _lock(self.folder):
            old = [c["name"] for c in self.classes()]
            renamed = {c["was"]: name for c, name in zip(wanted, names) if c.get("was")}
            if not set(renamed) <= set(old):
                raise TrainingProblem("The classes were changed meanwhile. Open the page again.")
            there = {name: self.readable(name) if labels.broken else labels for name, labels in self.all_labels().items()}
            used = Counter(s.label for labels in there.values() for s in labels.shapes)
            for gone in set(old) - set(renamed):
                if used[gone]:
                    raise TrainingProblem(f"The class {gone} is in use (labels: {used[gone]:,}). Give these labels another "
                                          "class first, or delete them.")
            self.begin()
            self._set_classes([{"name": name, "color": c["color"].lower()} for c, name in zip(wanted, names)])
            numbers_changed = [renamed.get(name) for name in old] != names[:len(old)]
            for picture, labels in there.items():
                if numbers_changed or any(renamed.get(s.label, s.label) != s.label for s in labels.shapes):
                    if labels.revision:
                        self._write(picture, replace(labels, shapes=tuple(
                            replace(s, label=renamed.get(s.label, s.label)) for s in labels.shapes)))
        _write_coco_later(self)

    # ── several pictures at once ──

    def finish(self, names: Iterable[str] | None = None) -> int:
        """Says of pictures with labels drawn by a person that they are
        finished (None: all of these). Returns how many it were."""
        done = 0
        with _lock(self.folder):
            for name, labels in self.all_labels().items():
                if labels.state == STARTED and (names is None or name in names):
                    self._write(name, replace(labels, checked=True))
                    done += 1
        return done

    def drop_ai(self) -> int:
        """Removes what the AI drew in unfinished pictures. Returns how many shapes."""
        dropped = 0
        with _lock(self.folder):
            for name, labels in self.all_labels().items():
                if labels.state == CHECK:
                    kept = tuple(s for s in labels.shapes if not s.ai)
                    dropped += len(labels.shapes) - len(kept)
                    self._write(name, replace(labels, shapes=kept))
        return dropped

    def add_ai(self, name: str, shapes: Iterable[Shape]) -> int:
        """What the AI found in an unfinished picture, in the place of what it
        found before. What a person drew stays, and isn't drawn a second time."""
        with _lock(self.folder):
            labels = self.labels(name)
            if labels.checked or labels.broken:
                return 0
            by_hand = [s for s in labels.shapes if not s.ai]
            new = without_doubles(self._fit(shapes), by_hand)
            if new or len(by_hand) < len(labels.shapes):
                self._write(name, replace(labels, shapes=(*by_hand, *new)))
            return len(new)

    def catch_up(self) -> dict[str, Labels]:
        """All labels. What was changed in another program, which writes only
        the JSON files, gets into the classes and into the files for YOLO and COCO."""
        there = self.all_labels()
        used = dict.fromkeys(s.label for labels in there.values() for s in labels.shapes)
        known = {c["name"] for c in self.classes()}
        written = {name: found.st_mtime_ns for name, found in _files(self.folder / YOLO).items()}
        late = [name for name, labels in there.items() if not labels.broken and (
            written.get(f"{name}.txt", -1) < int(labels.revision) if labels.checked else f"{name}.txt" in written)]
        if late or not known.issuperset(used):
            with _lock(self.folder):
                classes = self.classes()
                self._set_classes([*classes, *_new_classes(classes, [name for name in used if name not in {c["name"] for c in classes}])])
                for name in late:
                    self._write_yolo(name, self.labels(name))
            _write_coco_later(self)
        return there

    # ── for the page ──

    def overview(self) -> dict:
        there = self.catch_up()
        used = Counter(s.label for labels in there.values() for s in labels.shapes)
        return {
            "group": self.group, "folder": str(self.folder), "started": self.folder.is_dir(), "size": self.size,
            "gsd_cm": self.info.get("gsd_cm"), "shown": self.shown(),
            "classes": [{**c, "shapes": used[c["name"]]} for c in self.classes()],
            "counts": self._counts(there),
            "images": [{"name": p.name, "row": p.row, "column": p.column, "x": p.x, "y": p.y,
                        "state": there[p.name].state, "shapes": len(there[p.name].shapes)} for p in self.pictures]}

    def _counts(self, there: dict[str, Labels]) -> dict[str, int]:
        states = Counter(labels.state for labels in there.values())
        return {state: states[state] for state in STATES}

    def summary(self) -> dict:
        """For a list of projects."""
        there = self.all_labels()
        return {"group": self.group, "images": len(self.pictures), "size": self.size, "counts": self._counts(there),
                "shapes": sum(len(labels.shapes) for labels in there.values() if labels.checked),
                "shapes_all": sum(len(labels.shapes) for labels in there.values()),
                "classes": [c["name"] for c in self.classes()], "shown": self.shown(), "gsd_cm": self.info.get("gsd_cm")}

    def on_map(self) -> dict:
        """All shapes in the map's pixels: {classes, shapes: [[class, state, x1, y1, x2, y2, ...]]}."""
        numbers, out = self._numbers(), []
        for p in self.pictures:
            labels = self.labels(p.name)
            for s in labels.shapes:
                if s.label in numbers:
                    corners = [round(v, 1) for x, y in s.points for v in (x + p.x, y + p.y)]
                    out.append([numbers[s.label], int(s.ai and not labels.checked), *corners])
        return {"classes": self.classes(), "shapes": out}


def groups(root: Path) -> list[str]:
    """Those with pictures to label, the newest first."""
    newest: dict[str, str] = {}
    for folder in training_service.folders(root):
        info = training_service._info(folder)
        if info and not info.get("enhanced"):
            group = training_service.group_of(folder, info)
            newest[group] = max(newest.get(group, ""), info.get("made_at", ""))
    return sorted(newest, key=lambda g: (newest[g], g), reverse=True)


@lru_cache(maxsize=64)
def _pictures(table: str, _mtime: int) -> tuple[Picture, ...]:
    with open(table, newline="", encoding="utf-8") as fh:
        return tuple(Picture(Path(r["file"]).stem, int(r["row"]), int(r["column"]), int(r["x"]), int(r["y"]))
                     for r in csv.DictReader(fh))


_locks: dict[Path, threading.RLock] = {}
_locks_lock = threading.Lock()


def _lock(folder: Path) -> threading.RLock:
    with _locks_lock:
        return _locks.setdefault(folder, threading.RLock())


# ---------------------------------------------------------------------------
# the JSON files
# ---------------------------------------------------------------------------


def _files(folder: Path) -> dict[str, os.stat_result]:
    """What is in a folder now."""
    found = {}
    with suppress(FileNotFoundError):  # there is no such folder yet
        for entry in os.scandir(folder):
            with suppress(FileNotFoundError):  # a file that is being saved has another name for a moment
                found[entry.name] = entry.stat()
    return found


def _labels_in(path: Path, picture_px: int, found: os.stat_result | None = None) -> Labels:
    try:
        found = found or path.stat()
        return _read(str(path), found.st_mtime_ns, found.st_size, picture_px)
    except FileNotFoundError:
        return Labels()
    except OSError as exc:  # the disk, or a program that keeps it for itself: it may be over the next time
        log.warning("training: %s cannot be read: %s", path, exc)
        return Labels(revision="?", broken=True)


@lru_cache(maxsize=20_000)
def _read(path: str, mtime: int, _size: int, picture_px: int) -> Labels:
    try:
        with open(path, encoding="utf-8") as fh:
            found = from_json(json.load(fh), picture_px)
    except (ValueError, LookupError, TypeError, AttributeError) as exc:  # edited by hand, or still being written
        log.warning("training: %s cannot be read: %s", path, exc)
        found = Labels(broken=True)
    return replace(found, revision=str(mtime))


def from_json(said: dict, picture_px: int) -> Labels:
    """A file of X-AnyLabeling or LabelMe. It may have been made on a larger
    copy of the picture: the corners are brought back to `picture_px`."""
    f = picture_px / (said.get("imageWidth") or picture_px)
    shapes, others = [], []
    for s in said.get("shapes") or []:
        kind, points = s.get("shape_type") or "polygon", s.get("points") or []
        points = tuple((float(x) * f, float(y) * f) for x, y in points)
        if kind == "rectangle" and len(points) == 2:  # LabelMe: two opposite corners
            (a, b), (c, d) = points
            points = ((a, b), (c, b), (c, d), (a, d))
        if kind not in (*POLYGONS, "rectangle") or len(points) < 3 or not str(s.get("label") or "").strip():
            others.append(s)
            continue
        flags = {k: v for k, v in (s.get("flags") or {}).items() if k != "ai"}
        more = {k: v for k, v in s.items() if k not in ("label", "points", "score", "flags") and (k, v) not in _USUAL}
        if more.get("shape_type") in ("polygon", "rectangle"):
            del more["shape_type"]
        score = s.get("score")
        shapes.append(Shape(str(s["label"]).strip(), "rectangle" if kind == "rectangle" else "polygon", points,
                            bool((s.get("flags") or {}).get("ai")), float(score) if score is not None else None,
                            {**more, **({"flags": flags} if flags else {})}))
    more = {k: v for k, v in said.items() if k not in _KNOWN and v not in ({}, "", None)}
    if said.get("checked") == "failed":  # X-AnyLabeling: somebody looked at it, and it isn't right yet
        more["checked"] = "failed"
    return Labels(tuple(shapes), said.get("checked") is True, tuple(others), more=more)


_KNOWN = ("version", "shapes", "checked", "imagePath", "imageData", "imageHeight", "imageWidth")
_USUAL = (("group_id", None), ("description", ""), ("description", None), ("difficult", False), ("attributes", {}),
          ("kie_linking", []))


def _shape_json(s: Shape) -> dict:
    return {"label": s.label, "score": s.score, "points": [list(p) for p in s.points], "group_id": None, "description": "",
            "difficult": False, "shape_type": s.type, "attributes": {}, "kie_linking": [], **s.more,
            "flags": {**s.more.get("flags", {}), **({"ai": True} if s.ai else {})}}


# ---------------------------------------------------------------------------
# YOLO and COCO
# ---------------------------------------------------------------------------


def yolo_lines(shapes: Iterable[Shape], numbers: dict[str, int], size: float, boxes: bool = False) -> str:
    """One line for each: its class and its corners, in shares of the picture's
    side. `boxes`: the middle and the size of the box around it instead. (Not
    some of each: YOLO refuses a file with both.)"""
    out = []
    for s in shapes:
        if boxes:
            a, b, c, d = s.box
            values = (a + c) / 2, (b + d) / 2, c - a, d - b
        else:
            values = [v for point in s.points for v in point]
        out.append(" ".join([str(numbers[s.label]), *(f"{min(max(v / size, 0), 1):.6f}" for v in values)]))
    return "".join(f"{line}\n" for line in out)


def coco(pictures: Iterable[tuple[str, Iterable[Shape]]], classes: list[dict], size: int, scale: int = 1) -> dict:
    """`pictures`: file names with their shapes, in pictures of `size` pixels. `scale`: the pictures meant are that much larger."""
    images, annotations = [], []
    numbers = {c["name"]: i for i, c in enumerate(classes, 1)}
    for i, (file, shapes) in enumerate(pictures, 1):
        images.append({"id": i, "file_name": file, "width": size * scale, "height": size * scale})
        for s in shapes:
            a, b, c, d = (v * scale for v in s.box)
            annotations.append({
                "id": len(annotations) + 1, "image_id": i, "category_id": numbers[s.label], "iscrowd": 0,
                "segmentation": [[round(v * scale, 2) for point in s.points for v in point]],
                "area": round(s.area * scale**2, 2), "bbox": [round(v, 2) for v in (a, b, c - a, d - b)]})
    return {"info": {"description": "Made with AgroTwin, Training OP"}, "licenses": [], "images": images,
            "annotations": annotations, "categories": [{"id": i, "name": n, "supercategory": ""} for n, i in numbers.items()]}


_waiting: dict[Path, threading.Timer] = {}


def _write_coco_later(project: Project) -> None:
    with _locks_lock:
        before = _waiting.pop(project.folder, None)
        if before:
            before.cancel()
        timer = _waiting[project.folder] = threading.Timer(COCO_AFTER_S, _write_coco, [project])
        timer.daemon = True
        timer.start()


def _write_coco(project: Project) -> None:
    with _locks_lock:
        _waiting.pop(project.folder, None)
    if not project.folder.is_dir():
        return
    with _lock(project.folder):
        finished = [(f"{name}.jpg", labels.shapes) for name, labels in project.all_labels().items() if labels.checked]
        try:
            write_atomic(project.folder / COCO, json.dumps(coco(finished, project.classes(), project.size)).encode())
        except OSError as exc:
            log.warning("training: %s: %s", project.folder / COCO, exc)


def write_now(project: Project) -> None:
    """Brings coco.json up to date, if that is still to be done."""
    if project.folder in _waiting or not (project.folder / COCO).is_file():
        _write_coco(project)


# ---------------------------------------------------------------------------
# a dataset to train with
# ---------------------------------------------------------------------------


def split(pictures: Iterable[Picture], val_percent: int, with_plants: Iterable[str] = ()) -> set[str]:
    """The names of the pictures a model is tested on. They are whole patches of
    the field, 3 x 3 squares: a picture next to one it was trained on shows
    the same plants, or nearly, and would say little. Of the pictures in
    `with_plants` the same share is taken: without any the test says nothing."""
    patches: dict[tuple[int, int], set[str]] = {}
    for p in pictures:
        patches.setdefault(((p.row - 1) // 3, (p.column - 1) // 3), set()).add(p.name)
    everything = set().union(*patches.values())
    if len(everything) < 2 or val_percent <= 0:
        return set()
    # always the same ones for the same pictures
    order = sorted(patches, key=lambda patch: hashlib.sha256(f"{patch} {len(patches)}".encode()).digest())
    chosen: set[str] = set()
    for counted in (everything & set(with_plants), everything):
        wanted = max(1, round(len(counted) * val_percent / 100))
        if len(counted) < 2:
            continue
        for patch in order:
            names, before = patches[patch], len(chosen & counted)
            new = len(names & counted - chosen)
            if new and before < wanted and before + new <= max(wanted * 1.25, 1):
                chosen |= names
        if not chosen & counted:  # all in one or two patches
            chosen |= set(sorted(counted)[-wanted:])
    return chosen


def dataset(project: Project, set_name: str, started: bool = False, val_percent: int = 20, boxes: bool = False
            ) -> list[tuple[str, Path | bytes]]:
    """What a ZIP with the finished pictures of this set and their labels holds,
    ready for training. `started`: also the pictures with labels that nobody
    called finished. Names and contents (or files)."""
    folder = project.set_folder(set_name)
    info = training_service._info(folder)
    form, scale = info["options"]["format"], (info.get("enhanced") or {"scale": 1})["scale"]
    there = project.all_labels()
    use = [p for p in project.pictures if (there[p.name].checked or started and there[p.name].state == STARTED)
           and (folder / IMAGES / f"{p.name}.{form}").is_file()]
    if not use:
        raise TrainingProblem("No image is finished yet. Open one, label it, and press Done.")
    classes, numbers = project.classes(), project._numbers()
    val = split(use, val_percent, {p.name for p in use if there[p.name].shapes})
    top = f"{project.group}_dataset"
    out: list[tuple[str, Path | bytes]] = []
    for part in ("train", "val"):
        mine = [p for p in use if (p.name in val) == (part == "val")]
        for p in mine:
            out.append((f"{top}/labels/{part}/{p.name}.txt",
                        yolo_lines(there[p.name].shapes, numbers, project.size, boxes).encode()))
        out.append((f"{top}/annotations/instances_{part}.json", json.dumps(
            coco([(f"{p.name}.{form}", there[p.name].shapes) for p in mine], classes, project.size, scale)).encode()))
    for p in use:
        part = "val" if p.name in val else "train"
        said = project._as_json(p.name, _scaled(there[p.name], scale))
        said |= {"imagePath": f"../images/{part}/{p.name}.{form}", "imageHeight": project.size * scale,
                 "imageWidth": project.size * scale}
        out.append((f"{top}/json/{p.name}.json", json.dumps(said, ensure_ascii=False).encode()))
    yaml = "".join([
        f"# a dataset for Ultralytics YOLO:  yolo {'detect' if boxes else 'segment'} train data=data.yaml "
        f"model=yolo26n{'' if boxes else '-seg'}.pt\n",
        "train: images/train\n", f"val: images/{'val' if val else 'train'}\n", "names:\n",
        *(f"  {i}: {json.dumps(c['name'], ensure_ascii=False)}\n" for i, c in enumerate(classes))])
    out += [(f"{top}/data.yaml", yaml.encode()), (f"{top}/{CLASSES}", "".join(f"{c['name']}\n" for c in classes).encode()),
            (f"{top}/{README}", _DATASET.format(
                set=set_name, train=len(use) - len(val), val=len(val), px=project.size * scale,
                shapes=sum(len(there[p.name].shapes) for p in use), lines="box" if boxes else "polygon").encode())]
    out.sort(key=lambda entry: entry[0])
    for p in use:
        out.append((f"{top}/{IMAGES}/{'val' if p.name in val else 'train'}/{p.name}.{form}", folder / IMAGES / f"{p.name}.{form}"))
    return out


def _scaled(labels: Labels, scale: int) -> Labels:
    return labels if scale == 1 else replace(labels, shapes=tuple(
        replace(s, points=tuple((x * scale, y * scale) for x, y in s.points)) for s in labels.shapes))


def own_files(project: Project) -> list[tuple[str, Path]]:
    """What a ZIP of the labels alone holds: the folder as it is."""
    if not project.folder.is_dir():
        raise TrainingProblem("There are no labels yet.")
    project.catch_up()
    write_now(project)
    return [(f"{project.folder.name}/{p.relative_to(project.folder).as_posix()}", p)
            for p in sorted(project.folder.rglob("*")) if p.is_file() and not p.name.startswith(".")]


# ---------------------------------------------------------------------------
# labels from somewhere else
# ---------------------------------------------------------------------------


def bring_in(project: Project, files: list[tuple[str, bytes]], replace_mine: bool = False) -> dict:
    """Reads labels made in another program: JSON files of X-AnyLabeling or
    LabelMe, YOLO's .txt with their classes.txt, a COCO file, or a ZIP of these.
    They belong to the picture of the same name. Pictures that have labels here
    are left alone, unless `replace_mine`. They count as finished, but for
    files that say they are not. Returns what happened."""
    found: dict[str, Labels] = {}
    texts, class_names = {}, None
    for name, raw in _unpacked(files):
        path = PurePosixPath(name.replace("\\", "/"))
        try:
            if path.name.lower() == CLASSES:
                class_names = [line.strip() for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
            elif path.suffix.lower() == ".txt":
                texts[path.stem] = raw.decode("utf-8-sig")
            elif path.suffix.lower() == ".json":
                said = json.loads(raw)
                if isinstance(said, dict) and "annotations" in said and "images" in said:
                    found |= _from_coco(said, project.size)
                elif isinstance(said, dict) and "shapes" in said:
                    made = from_json(said, project.size)
                    # LabelMe has no word on that: a file it wrote is a finished picture
                    found[path.stem] = made if "checked" in said else replace(made, checked=True)
        except (ValueError, LookupError, TypeError, AttributeError) as exc:
            raise TrainingProblem(f"{path.name} can't be read as labels ({exc}).") from exc
    names = {p.name for p in project.pictures}
    strangers = sum(1 for stem, text in texts.items() if stem not in names and _YOLO_LINE.match(text))
    texts = {stem: text for stem, text in texts.items() if stem in names}
    if texts and class_names is None:
        class_names = [c["name"] for c in project.classes()]
    for stem, text in texts.items():
        found[stem] = _from_yolo(stem, text, class_names or [], project.size)
    known = {name: labels for name, labels in found.items() if name in names}
    if not known:
        raise TrainingProblem("None of these files belongs to one of these images: a label file has its image's name, such "
                              f"as {project.pictures[0].name}.json or .txt.")
    written = kept = shapes = 0
    with _lock(project.folder):
        for name, labels in known.items():
            now = project.labels(name)
            if now.revision and now.state != CHECK and not replace_mine:
                kept += 1
                continue
            fitting = tuple(project._fit(labels.shapes))
            project._write(name, replace(labels, shapes=fitting))
            written += 1
            shapes += len(fitting)
    return {"images": written, "kept": kept, "unknown": len(found) - len(known) + strangers, "shapes": shapes}


_YOLO_LINE = re.compile(r"\s*\d+(\s+[\d.eE+-]+){4}")  # so a README is not taken for labels


def _unpacked(files: list[tuple[str, bytes]]) -> Iterable[tuple[str, bytes]]:
    total = 0
    for name, raw in files:
        if not name.lower().endswith(".zip"):
            yield name, raw
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                for entry in archive.infolist():
                    if entry.filename.lower().endswith((".json", ".txt")):
                        total += entry.file_size
                        if total > IMPORT_BYTES:
                            raise TrainingProblem("The ZIP holds too much. Add the label files without the images.")
                        yield entry.filename, archive.read(entry)
        except zipfile.BadZipFile as exc:
            raise TrainingProblem(f"{name} can't be opened as a ZIP.") from exc


def _from_yolo(name: str, text: str, classes: list[str], size: int) -> Labels:
    shapes = []
    for line in text.splitlines():
        if not line.strip():
            continue
        number, *values = line.split()
        if int(float(number)) >= len(classes):
            raise TrainingProblem(f"{name}.txt has a class number {number}, but there are only {len(classes)} classes. Add the "
                                  "classes.txt that belongs to these files.")
        v = [float(value) * size for value in values]
        if len(v) in (4, 5):  # a box (and how sure a model was)
            x, y, w, h = v[:4]
            a, b, c, d = x - w / 2, y - h / 2, x + w / 2, y + h / 2
            points = ((a, b), (c, b), (c, d), (a, d))
        else:
            points = tuple(zip(v[::2], v[1::2]))
        shapes.append(Shape(classes[int(float(number))], "rectangle" if len(v) in (4, 5) else "polygon", points))
    return Labels(tuple(shapes), checked=True)


def _from_coco(said: dict, size: int) -> dict[str, Labels]:
    classes = {c["id"]: str(c["name"]) for c in said.get("categories", [])}
    images = {i["id"]: i for i in said["images"]}
    shapes: dict = {i: [] for i in images}
    for a in said["annotations"]:
        image = images[a["image_id"]]
        f = size / (image.get("width") or size)
        parts = a.get("segmentation")
        if isinstance(parts, list) and parts and isinstance(parts[0], list):
            outlines = [tuple((x * f, y * f) for x, y in zip(p[::2], p[1::2])) for p in parts if len(p) >= 6]
            kind = "polygon"
        else:
            x, y, w, h = (v * f for v in a["bbox"])
            outlines, kind = [((x, y), (x + w, y), (x + w, y + h), (x, y + h))], "rectangle"
        shapes[a["image_id"]] += [Shape(classes[a["category_id"]], kind, points) for points in outlines]
    return {PurePosixPath(str(image["file_name"]).replace("\\", "/")).stem: Labels(tuple(shapes[i]), checked=True)
            for i, image in images.items()}


# ---------------------------------------------------------------------------
# small things
# ---------------------------------------------------------------------------


def _class_name(name: str) -> str:
    name = " ".join(name.split())
    if not name or len(name) > 60:
        raise TrainingProblem("Give the class a name of 1 to 60 letters.")
    return name


def _new_classes(there: list[dict], names: Iterable[str]) -> list[dict]:
    """New classes with these names, each with the first colour that is free."""
    out: list[dict] = []
    for name in dict.fromkeys(names):
        taken = {c["color"] for c in (*there, *out)}
        n = len(there) + len(out)
        out.append({"name": name, "color": next((c for c in COLOURS if c not in taken), COLOURS[n % len(COLOURS)])})
    return out


def without_doubles(shapes: list[Shape], there: list[Shape], share: float = 0.5) -> list[Shape]:
    """`shapes` without those that lie mostly on one that is there."""
    from shapely import STRtree
    from shapely.geometry import Polygon

    if not shapes or not there:
        return shapes
    drawn = [Polygon(s.points).buffer(0) for s in there]
    tree, out = STRtree(drawn), []
    for s in shapes:
        mine = Polygon(s.points).buffer(0)
        common = ((mine.intersection(drawn[i]).area, drawn[i].area) for i in tree.query(mine))
        if all(c < share * min(mine.area, other) for c, other in common):
            out.append(s)
    return out


def _title(layer: str, method: str | None, scale: int) -> str:
    """What a kind of pictures is called on the page."""
    from app.services.training_upscale import METHODS

    title = "RGB" if layer in RGB else layer.replace("_", " ") if layer in crop_service.LAYERS.values() else layer
    return f"{title}, {METHODS[method].title} {scale}×" if method in METHODS else title


_ABOUT = """These are the labels of the images in the folders next to this one.
They were made with AgroTwin (Training OP, Annotate). One label fits all images
of the same square: the photo, every band, every vegetation index, and what was
enhanced from them.

json/         one file for each image, as X-AnyLabeling and LabelMe have them.
              To go on labelling in X-AnyLabeling: open the folder "images" of the
              photos, then File > Change Output Directory > this json folder.
yolo/         the finished images for YOLO: class number and the corners of each
              polygon, in shares of the image's width and height. An empty file is
              an image without any weeds.
coco.json     the finished images in the COCO form.
classes.txt   the classes; the first one is number 0.

Change labels in AgroTwin or in the json files: AgroTwin writes the other files
from them.
"""

_DATASET = """Images and labels for training a model, made with AgroTwin (Training OP).

Images: {set}, {px} x {px} pixels. {train} to train with, {val} to test with.
Labels: {shapes}

images/train, images/val     the images
labels/train, labels/val     YOLO: one line for each {lines}. An empty file is an image without weeds.
annotations/                 the same labels in the COCO form
json/                        the same labels for X-AnyLabeling and LabelMe
data.yaml                    for Ultralytics YOLO
classes.txt                  the classes; the first one is number 0

The images to test with are whole patches of the field, not single images in between:
a model must not be tested on plants it has seen at the edge of the next image.
"""
