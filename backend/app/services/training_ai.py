"""AI that helps to label the pictures of Training OP (training_labels):

- `outline`: one click on a plant, and SAM 2.1 draws its outline. Without SAM,
  or without a graphics card and its packages, the green around the click does.
- `label_all`: looks for plants in all pictures: with YOLOE, which is shown the
  ones that are outlined already ("similar"), with a model that was trained here
  on earlier labels ("model": training_learn), or with an AI that is told in
  words what to look for ("typed": training_typed). SAM then draws the exact
  outline of each find.

What a model finds is a proposal. It is kept apart from a person's labels until
that person has looked at the picture (training_labels.Shape.ai).

The models look at the colour photos in their own pixels, in parts as large as
they were made for: a picture that is scaled down loses the small weeds.
"""

from __future__ import annotations

import gc
import logging
import math
import threading
import time
from collections import Counter
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from app.services import (
    detector_service,  # noqa: F401  before Ultralytics is loaded: its settings (offline, folders)
    gpu,
    training_jobs,
    training_models,
    training_service,
)
from app.services.training_labels import Project, Shape, without_doubles
from app.services.training_service import IMAGES, RGB, TrainingProblem

if TYPE_CHECKING:
    from app.services.training_typed import Typed, Wish

log = logging.getLogger(__name__)

KEEP_LOADED_S = 300.0  # the models leave the GPU when nobody used them for so long
GPU_BYTES = {"sam": 700 * 1024**2, "yoloe": 1500 * 1024**2, "model": 1200 * 1024**2, "sam3": 3900 * 1024**2}  # what they take there
CLICK_PX = 256  # the part of the picture around a click that SAM looks at: its outlines are finer than in the whole
REFINE_PX = 512  # the same, for all finds that lie in it
LOOK_PX = 1024  # the largest part the finders look at
LOOK_OVERLAP = 192  # the parts share this much: a plant on the edge of one is whole in the next
FINDER_PX = 1280  # what YOLOE makes of a part: it finds small plants better then
MOST_EXAMPLES = 24  # pictures YOLOE learns from
MEASURED = 10  # of them, on which its score for the examples is measured
WEAKEST = 0.03  # a lower score of YOLOE's says nothing
SMALLEST_PX = 12  # square pixels: less is no plant
NO_EXAMPLES = "Outline some weeds first, in two or three images: the AI then looks for more of the same."
GREEN = 0.06  # how much more green than red and blue a leaf is (excess green, of the sum of the three)
SIMPLER = 1.0  # pixels an outline may be off after corners that say nothing were left out: with less it follows the steps of the pixels


# ---------------------------------------------------------------------------
# the models, while they are in use
# ---------------------------------------------------------------------------

_using = threading.RLock()  # one look at a time: a click waits for one picture of a job
_loaded: dict[str, tuple[str, object]] = {}  # each with the place it is in: "cuda" or "cpu"
_timer: threading.Timer | None = None


@contextmanager
def _model(key: str, kind: str, load: Callable[[str], object]):
    """The model called `key`, loaded on the GPU when that has room and no map of
    a flight is made on it, else on the processor. It stays there for the next use."""
    global _timer
    with _using:
        if _timer:
            _timer.cancel()
        try:
            if _loaded.get(key, ("cpu",))[0] == "cpu":
                place = _place(kind)
                if place == "cpu" and kind == "sam3" and len(_loaded) > (key in _loaded):
                    free()  # the others stand in the way of the largest
                    place = _place(kind)
                if key not in _loaded or place == "cuda":
                    _loaded[key] = place, load(place)
            yield _loaded[key][1]
        except Exception as exc:
            if type(exc).__name__ != "OutOfMemoryError":
                raise
            free()
            raise TrainingProblem("The graphics card has no memory left for this. Close other programs that use it (Ask AI, "
                                  "the 3D view), then try again.") from exc
        finally:
            _timer = threading.Timer(KEEP_LOADED_S, free)
            _timer.daemon = True
            _timer.start()


def _place(kind: str) -> str:
    gpu.release_gpu_memory()  # torch keeps what it used: with that given back, what is free is known
    return "cuda" if training_jobs.gpu_room() >= GPU_BYTES[kind] and not training_jobs.flight_on_gpu() else "cpu"


def free() -> None:
    """Gives the GPU's memory back."""
    with _using:
        if _loaded:
            _loaded.clear()
            gc.collect()  # these models refer to themselves: else they stay there until Python happens to tidy up
        gpu.release_gpu_memory()


training_jobs.give_back.append(free)


def _load_sam(device: str):
    path = training_models.need("sam")
    from ultralytics.models.sam import SAM2Predictor

    return _Sam(SAM2Predictor(overrides=dict(conf=0.0, task="segment", mode="predict", imgsz=1024, model=str(path),
                                             device=device, verbose=False, save=False)))


class _Sam:
    """SAM 2.1. Looking at a picture takes a while, a click on it does not: the
    last look is kept."""

    def __init__(self, predictor):
        self._predictor, self._seen = predictor, None

    def look(self, key, picture: np.ndarray) -> None:
        if self._seen != key:
            self._seen = None
            self._predictor.reset_image()
            self._predictor.set_image(np.ascontiguousarray(picture))
            self._seen = key

    def at(self, points: np.ndarray, kinds: list[int], box: np.ndarray | None = None) -> list[tuple[np.ndarray, float]]:
        """What may be meant by these points (kinds: 1 on it, 0 beside it), and
        the box around it: one mask, or three for a single point, and how sure
        SAM is of each."""
        more = {} if box is None else {"bboxes": [box.tolist()]}
        found = self._predictor(points=[points.tolist()], labels=[kinds], multimask_output=len(kinds) == 1 and box is None, **more)[0]
        return list(zip(self._masks(found), found.boxes.conf.tolist())) if found.masks is not None else []

    def inside(self, boxes: np.ndarray) -> list[np.ndarray | None]:
        """The plant in each of these boxes."""
        found = self._predictor(bboxes=boxes.tolist(), multimask_output=False)[0]
        masks = self._masks(found)
        return masks if len(masks) == len(boxes) else [None] * len(boxes)

    @staticmethod
    def _masks(found) -> list[np.ndarray]:
        return [] if found.masks is None else list(found.masks.data.cpu().numpy() > 0)


# ---------------------------------------------------------------------------
# pictures, masks and outlines
# ---------------------------------------------------------------------------


def _picture(folder: Path, name: str) -> np.ndarray:
    """A picture of a set as the models take it: (height, width, 3), blue first."""
    path = folder / IMAGES / f"{name}.{training_service._info(folder)['options']['format']}"
    if not path.is_file():
        raise TrainingProblem("The image is not there any more.")
    return np.ascontiguousarray(training_service.read_picture(path)[..., ::-1])


def _polygon(mask: np.ndarray, at: tuple[float, float] | None = None) -> np.ndarray | None:
    """The outline of the part of the mask at this place, or of its largest
    part: corners in pixels, on the pixels' edges."""
    import cv2

    mask = mask.astype(np.uint8)
    if mask.sum() > 25 * SMALLEST_PX:
        mask = cv2.medianBlur(mask, 5)  # without the single pixels that stick out
    count, parts, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count < 2:
        return None
    part = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
    if at is not None:
        x, y = (min(max(int(v), 0), n - 1) for v, n in zip(at, mask.shape[::-1]))
        part = int(parts[y, x]) or part
    x, y, w, h, size = stats[part]
    if size < SMALLEST_PX:
        return None
    # four times as large, so that the outline runs around the pixels, not through their middles
    fine = np.kron((parts[y:y + h, x:x + w] == part).astype(np.uint8), np.ones((4, 4), np.uint8))
    outline = max(cv2.findContours(np.pad(fine, 1), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)
    outline = cv2.approxPolyDP(outline, SIMPLER * 4, closed=True)[:, 0].astype(float)
    return (outline - 0.5) / 4 + (x, y) if len(outline) >= 3 else None


def _touches_edge(mask: np.ndarray, window: tuple[int, int, int, int], size: int) -> bool:
    """The mask goes on outside the window, where the picture does."""
    x, y, w, h = window
    return bool((x > 0 and mask[:, 0].any()) or (y > 0 and mask[0].any())
                or (x + w < size and mask[:, -1].any()) or (y + h < size and mask[-1].any()))


def _around(x: float, y: float, side: int, size: int) -> tuple[int, int, int, int]:
    """A square part of the picture with this place in its middle, or near its
    edge. In steps, so that the next click close by sees the same part."""
    side = min(side, size)
    step = max(1, side // 4)
    a, b = (min(max(0, round((v - side / 2) / step) * step), size - side) for v in (x, y))
    return a, b, side, side


# ---------------------------------------------------------------------------
# one click
# ---------------------------------------------------------------------------


def outline(project: Project, name: str, points: list[tuple[float, float, int]], box: tuple[float, ...] | None = None,
            set_name: str | None = None, with_ai: bool = True) -> dict:
    """The plant at these places (x, y, and 1: on it, 0: not part of it), or in
    the box (x1, y1, x2, y2): {"by": "sam" | "colour", "outlines": [corners],
    "best": 0}. It isn't always clear what is meant - a leaf, a plant, a patch -
    so there can be several outlines, the smallest first; `best` is the likely
    one. `set_name`: the pictures that are looked at, when they are photos."""
    project.picture(name)
    if not points and box is None:
        raise TrainingProblem("Click on a plant first.")
    folder, scale = _looked_at(project, set_name)
    picture = _picture(folder, name)
    size = picture.shape[0] / scale
    xs, ys = zip(*((px, py) for px, py, _ in points), *((box[:2], box[2:]) if box else ()))
    x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    side = max(CLICK_PX * (0.75 if box else 1), max(max(xs) - min(xs), max(ys) - min(ys)) * 1.6)
    by_sam = with_ai and training_models.ready("sam")
    while True:
        window = _around(x, y, math.ceil(side), round(size))
        found, best, cut = (_by_sam if by_sam else _by_colour)(picture, scale, window, points, box, (str(folder), name))
        if not cut or window[2] >= size:
            break
        side = window[2] * 2
    return {"by": "sam" if by_sam else "colour", "best": best,
            "outlines": [[(round(px, 2), round(py, 2)) for px, py in o] for o in found]}


def _in_order(found: list[tuple[np.ndarray, bool]]) -> tuple[list[np.ndarray], int, bool]:
    """Of outlines, the likely ones first, and whether the whole of each is in
    the window: those to choose from, the smallest first; the likely one's
    place among them; and whether the window cuts through all of them."""
    whole = [o for o, complete in found if complete]
    kept: list[np.ndarray] = []
    for o in whole or [o for o, _ in found[:1]]:
        if all(abs(_area(o) - _area(other)) >= 0.1 * _area(o) for other in kept):
            kept.append(o)
    order = sorted(kept, key=_area)
    return order, next((i for i, o in enumerate(order) if o is kept[0]), 0), bool(found) and not whole


def _looked_at(project: Project, set_name: str | None) -> tuple[Path, int]:
    """The set a click is on, and how much larger its pictures are: the one that
    is shown, when it shows photos."""
    for shown in project.shown():
        if shown["name"] == set_name and shown["layer"] in RGB:
            return project.set_folder(set_name), shown["scale"]
    folder = project.photos()
    if folder is None:
        raise TrainingProblem("The images of this set are not there any more.")
    return folder, 1


def _cut(picture: np.ndarray, scale: int, window: tuple[int, int, int, int]) -> np.ndarray:
    x, y, w, h = (v * scale for v in window)
    return picture[y:y + h, x:x + w]


def _by_sam(picture, scale, window, points, box, key) -> tuple[list[np.ndarray], int, bool]:
    x, y = window[:2]
    with _model("sam", "sam", _load_sam) as sam:
        sam.look((*key, window), _cut(picture, scale, window))
        around = None if box is None else (np.array(box) - (x, y, x, y)) * scale
        if points:
            masks = sam.at((np.array([p[:2] for p in points], float) - (x, y)) * scale, [int(p[2]) for p in points], around)
        else:
            masks = [(mask, 1.0) for mask in sam.inside(around[None])]
    first = next((((px - x) * scale, (py - y) * scale) for px, py, kind in points if kind), None)
    found = []
    for mask, _ in sorted(masks, key=lambda m: -m[1]):
        if mask is not None and (corners := _polygon(mask, first)) is not None:
            found.append((corners / scale + (x, y), not _touches_edge(mask, window, round(picture.shape[0] / scale))))
    return _in_order(found)


def _by_colour(picture, scale, window, points, box, _key) -> tuple[list[np.ndarray], int, bool]:
    """Without AI: the green around the click. Where the click is not on
    something green, what has the same colour."""
    import cv2

    x, y = window[:2]
    part = cv2.GaussianBlur(_cut(picture, scale, window), (0, 0), 0.8 * scale)
    b, g, r = (part[..., i].astype(np.float32) for i in range(3))
    green = (2 * g - r - b) / np.maximum(r + g + b, 1)
    on = [((px - x) * scale, (py - y) * scale) for px, py, kind in points if kind]
    if box is not None:
        a, c, d, e = ((v - o) * scale for v, o in zip(box, (x, y, x, y)))
        limit = np.zeros(green.shape, bool)
        limit[max(0, int(c)):int(e), max(0, int(a)):int(d)] = True
        most = float(np.percentile(green[limit], 90)) if limit.any() else 0.0
        on, masks = [None], [limit & (green > max(GREEN, 0.4 * most))]
    elif not on:
        return [], 0, False
    else:
        px, py = (min(max(int(v), 0), part.shape[0] - 1) for v in on[0])
        here = float(green[max(0, py - 1):py + 2, max(0, px - 1):px + 2].mean())
        if here > GREEN:
            masks = [green > max(0.04, here * share) for share in (0.6, 0.85, 0.35)]  # the first fits best
        else:
            lab = cv2.cvtColor(part, cv2.COLOR_BGR2LAB).astype(np.float32)
            away = np.linalg.norm(lab - lab[py, px], axis=2)
            masks = [away < limit for limit in (14, 24)]
    others = [(int((px - x) * scale), int((py - y) * scale)) for px, py, kind in points if not kind]
    found = []
    for mask in masks:
        mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        for px, py in others:
            cv2.circle(mask, (px, py), 6 * scale, 0, -1)
        corners = next((c for place in on if (c := _polygon(mask, place)) is not None), None)
        if corners is not None:
            whole = box is not None or not _touches_edge(_filled(corners, mask.shape), window, round(picture.shape[0] / scale))
            found.append((corners / scale + (x, y), whole))
    return _in_order(found)


def _filled(polygon: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    import cv2

    return cv2.fillPoly(np.zeros(shape, np.uint8), [np.round(polygon).astype(np.int32)], 1) > 0


def _area(polygon: np.ndarray) -> float:
    x, y = polygon.T
    return float(abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2)


# ---------------------------------------------------------------------------
# finding plants
# ---------------------------------------------------------------------------


@dataclass
class Find:
    box: np.ndarray  # x1, y1, x2, y2
    score: float
    label: str
    outline: np.ndarray | None  # as the finder saw it
    cut: bool = False  # by the edge of the part of the picture it was seen in


def parts(size: int, most: int = LOOK_PX, overlap: int = LOOK_OVERLAP) -> list[tuple[int, int]]:
    """Where the squares begin and how large they are that a finder looks at, along one side of a picture."""
    if size <= most * 1.25:  # nearly: one look is enough
        return [(0, size)]
    count = math.ceil((size - overlap) / (most - overlap))
    return [(round(i * (size - most) / (count - 1)), most) for i in range(count)]


def _in_parts(picture: np.ndarray, look: Callable[[np.ndarray], list[Find]], most: int = LOOK_PX,
              overlap: int = LOOK_OVERLAP) -> list[Find]:
    """What `look` finds in the picture's parts, put together."""
    found = []
    for y, height in parts(picture.shape[0], most, overlap):
        for x, width in parts(picture.shape[1], most, overlap):
            part = picture[y:y + height, x:x + width]
            if not part.any():  # outside the field
                continue
            for f in look(np.ascontiguousarray(part)):
                a, b, c, d = f.box
                f.cut = bool((x and a < 2) or (y and b < 2) or (x + width < picture.shape[1] and c > width - 2)
                             or (y + height < picture.shape[0] and d > height - 2))
                f.box = f.box + (x, y, x, y)
                f.outline = None if f.outline is None else f.outline + (x, y)
                found.append(f)
    return _once(found)


def _shared(one, other) -> float:
    """How much two boxes have in common: the common part of all they cover."""
    a, b, c, d = one
    e, f, g, h = other
    width, height = min(c, g) - max(a, e), min(d, h) - max(b, f)
    if width <= 0 or height <= 0:
        return 0.0
    return width * height / ((c - a) * (d - b) + (g - e) * (h - f) - width * height)


def _once(found: list[Find]) -> list[Find]:
    """Of finds that lie on each other, the surest; one that was seen whole before one that was cut off."""
    out: list[Find] = []
    for f in sorted(found, key=lambda f: (f.cut, -f.score)):
        a, b, c, d = f.box
        mine = max((c - a) * (d - b), 1e-6)
        for o in out:
            w, h = min(c, o.box[2]) - max(a, o.box[0]), min(d, o.box[3]) - max(b, o.box[1])
            other = (o.box[2] - o.box[0]) * (o.box[3] - o.box[1])
            if w > 0 and h > 0 and w * h > 0.6 * min(mine, other):
                if f.cut and f.label == o.label:
                    o.score = max(o.score, f.score)
                break
        else:
            out.append(f)
    return out


def _finds(result, names: list[str]) -> list[Find]:
    """Ultralytics' result as finds."""
    if result.boxes is None or not len(result.boxes):
        return []
    masks = result.masks.data.cpu().numpy() > 0 if result.masks is not None else [None] * len(result.boxes)
    out = []
    for box, score, label, mask in zip(result.boxes.xyxy.cpu().numpy(), result.boxes.conf.tolist(),
                                       result.boxes.cls.tolist(), masks):
        out.append(Find(box.astype(float), float(score), names[int(label)], None if mask is None else _polygon(mask)))
    return out


class _Leaves:
    """Tells by the colour and the texture of the leaves whether a find is such
    a plant or the crop. YOLOE knows plants, but not which of them are weeds:
    of 157 finds in a soybean field 150 were soybeans, and this left the 7.

    What was outlined is compared with all other green in the same pictures
    (linear discriminant analysis). Where the two look alike, it says nothing."""

    def __init__(self, folder: Path, examples: list[tuple[str, list[Shape]]], without: list[str]):
        chosen = np.random.default_rng(0)
        like: dict[str, list[np.ndarray]] = {}
        other = []
        for name, shapes in [*examples, *((name, []) for name in without)]:
            seen, green = self._look(_picture(folder, name))
            outlined = np.zeros(green.shape, bool)
            for s in shapes:
                inside = _filled(np.array(s.points), green.shape)
                outlined |= inside
                if inside.sum() and (inside & green).sum() > 0.2 * inside.sum():
                    like.setdefault(s.label, []).append(chosen.permutation(seen[inside & green])[:2000])
            other.append(chosen.permutation(seen[green & ~outlined])[:6000])
            training_jobs.check()
        self._rules: dict[str, tuple[np.ndarray, float, float]] = {}
        rest = np.vstack(other)
        for label, mine in like.items():
            these = np.vstack(mine)
            if min(len(these), len(rest)) < 200:
                continue
            spread = (np.cov(these.T) + np.cov(rest.T)) / 2 + np.eye(rest.shape[1]) * 1e-3
            a, b = these.mean(axis=0), rest.mean(axis=0)
            rule = np.linalg.solve(spread, a - b)
            self._rules[label] = rule, float(rule @ (a + b) / 2), float(rule @ (a - b))

    @staticmethod
    def _look(picture: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Each pixel's colour, that of its surroundings and how much it varies there; and where it is green."""
        import cv2

        lab = cv2.cvtColor(picture.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
        mean = cv2.GaussianBlur(lab, (0, 0), 4)
        varies = np.sqrt(np.maximum(cv2.GaussianBlur(lab**2, (0, 0), 4) - mean**2, 0))
        b, g, r = np.moveaxis(cv2.GaussianBlur(picture, (0, 0), 1).astype(np.float32), -1, 0)
        return np.dstack([cv2.GaussianBlur(lab, (0, 0), 1.2), mean, varies]), (2 * g - r - b) / np.maximum(r + g + b, 1) > GREEN

    def weigh(self, picture: np.ndarray, finds: list[Find]) -> None:
        """Takes sureness from finds whose leaves look like the other plants."""
        finds = [f for f in finds if f.label in self._rules]
        if not finds:
            return
        seen, green = self._look(picture)
        for f in finds:
            rule, middle, apart = self._rules[f.label]
            x1, y1, x2, y2 = (int(v) for v in f.box)
            corners = f.outline if f.outline is not None else np.array([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])
            there = _filled(corners, green.shape) & green
            speaks_for = float((seen[there] @ rule - middle).mean()) if there.sum() > SMALLEST_PX else -apart / 2
            f.score *= min(1.0, (1 + math.exp(-apart / 2)) / (1 + math.exp(-max(speaks_for, -50))))


def look_for(yoloe, things: list[str], meaning) -> None:
    """Tells YOLOE what to find, unless it knows: Ultralytics makes a copy of
    the whole model each time."""
    if getattr(yoloe, "told", None) is not meaning:
        yoloe.set_classes(things, meaning)
        yoloe.told = meaning


class Similar:
    """Finds what looks like the plants that are outlined already.

    YOLOE's own scores depend much on the examples: the same weeds got 0.2
    with some and 0.6 with others. So they are given in shares of the score the
    examples themselves get (`_measure`): 1 is as sure as about those."""

    def __init__(self, project: Project):
        training_models.need("yoloe")
        self.examples = self._choose(project)
        if not self.examples:
            raise TrainingProblem(NO_EXAMPLES)
        self.labels = sorted({s.label for _, shapes in self.examples for s in shapes})
        self._folder, _ = _looked_at(project, None)
        self._usual = 1.0
        with _model("yoloe", "yoloe", self._load) as (model, looker):
            self._looks_like = self._learn(model, looker)
        self._usual = self._measure()
        self._leaves = _Leaves(self._folder, self.examples, self._without(project))

    @staticmethod
    def _choose(project: Project) -> list[tuple[str, list[Shape]]]:
        """Pictures with plants a person outlined, or looked at: those with the
        most first, and of each class some."""
        there = [(name, [s for s in labels.shapes if labels.checked or not s.ai])
                 for name, labels in project.all_labels().items()]
        there = sorted(((n, s) for n, s in there if s), key=lambda e: -len(e[1]))
        out, seen = [], Counter()
        for name, shapes in there:
            if len(out) < MOST_EXAMPLES or any(seen[s.label] < 3 for s in shapes):
                out.append((name, shapes))
                seen.update(s.label for s in shapes)
        return out[:MOST_EXAMPLES * 2]

    @staticmethod
    def _without(project: Project) -> list[str]:
        """A few finished pictures in which nothing was outlined: all the green in them is something else."""
        names = [name for name, labels in project.all_labels().items() if labels.checked and not labels.shapes]
        return names[:: max(1, len(names) // MEASURED)][:MEASURED]

    @staticmethod
    def _load(device: str):
        from ultralytics import YOLOE
        from ultralytics.models.yolo.yoloe import YOLOEVPSegPredictor

        model = YOLOE(str(training_models.need("yoloe")))
        model.to(device)
        looker = YOLOEVPSegPredictor(overrides=dict(task="segment", mode="predict", imgsz=FINDER_PX, batch=1, save=False,
                                                    verbose=False, device=device, conf=0.05))
        return model, looker

    def _learn(self, model, looker):
        """What each class looks like, as YOLOE puts it: the mean over the examples."""
        import torch

        total: dict[str, torch.Tensor] = {}
        for i, (name, shapes) in enumerate(self.examples, 1):
            picture = _picture(self._folder, name)
            for y, height in parts(picture.shape[0]):
                for x, width in parts(picture.shape[1]):
                    inside = [(s.label, np.array(s.box) - (x, y, x, y)) for s in shapes
                              if s.box[0] >= x and s.box[1] >= y and s.box[2] <= x + width and s.box[3] <= y + height]
                    if not inside:
                        continue
                    here = sorted({label for label, _ in inside})
                    looker.set_prompts(dict(bboxes=np.array([box for _, box in inside], float),
                                            cls=np.array([here.index(label) for label, _ in inside])))
                    if looker.model is None:
                        looker.setup_model(model=model.model, verbose=False)
                    with torch.inference_mode():
                        seen = looker.get_vpe(np.ascontiguousarray(picture[y:y + height, x:x + width])).clone()[0]
                    for label, vector in zip(here, seen):
                        weight = sum(other == label for other, _ in inside) ** 0.5  # many plants say more, but not as much more
                        total[label] = total.get(label, 0) + vector * weight
            training_jobs.report(i, len(self.examples), "images")
        if set(total) != set(self.labels):  # larger than the parts that are looked at
            self.labels = sorted(total)
            if not self.labels:
                raise TrainingProblem("The outlined areas are too large to learn from. Outline single weeds or small patches.")
        together = torch.stack([total[label] for label in self.labels])[None]
        return together / together.norm(dim=-1, keepdim=True)

    def _measure(self) -> float:
        """The score the examples get, half of them more and half of them less."""
        scores = []
        for name, shapes in self.examples[:MEASURED]:
            found = self._find(_picture(self._folder, name), WEAKEST)
            for s in shapes:
                scores.append(max((f.score for f in found if f.label == s.label and _shared(f.box, s.box) > 0.3), default=WEAKEST))
            training_jobs.check()
        return float(np.median(scores))

    def still_right(self, project: Project) -> bool:
        """What it learned is what it would learn now, or nearly: with many examples a few new ones change little."""
        now = self._choose(project)
        return now == self.examples or len(now) > 6 and abs(len(now) - len(self.examples)) <= 0.3 * len(self.examples) \
            and {s.label for _, shapes in now for s in shapes} == set(self.labels)

    def __call__(self, name: str, confidence: float) -> list[Find]:
        picture = _picture(self._folder, name)
        found = self._find(picture, max(WEAKEST, confidence * self._usual))
        for f in found:
            f.score = min(f.score / self._usual, 1.0)
        self._leaves.weigh(picture, found)
        return [f for f in found if f.score >= confidence]

    def _find(self, picture: np.ndarray, lowest: float) -> list[Find]:
        with _model("yoloe", "yoloe", self._load) as (model, _):
            look_for(model, self.labels, self._looks_like)  # somebody else may have looked for other plants meanwhile
            return _in_parts(picture, lambda part: _finds(model.predict(
                part, imgsz=FINDER_PX, conf=lowest, verbose=False, retina_masks=True)[0], self.labels))


class Trained:
    """Finds plants with a model that was trained here."""

    def __init__(self, project: Project, model_name: str):
        from app.services import training_learn

        self.about = training_learn.model(model_name)
        problem = training_models.package_problem("ultralytics")
        if problem:
            raise TrainingProblem(problem)
        self._weights, self._name = self.about["weights"], model_name
        self.labels = self.about["classes"]
        wanted = self.about["pictures"]
        shown = next((s for s in project.shown() if training_learn.same_kind(s, wanted)), None)
        if shown is None:
            raise TrainingProblem(f"{model_name} was trained on other images ({wanted['title']}), and this orthophoto has none "
                                  "of that kind. Make them first.")
        self._folder, self._scale = project.set_folder(shown["name"]), shown["scale"]
        if wanted["layer"] in RGB and not shown["method"]:
            self._folder = project.photos() or self._folder
        gsd = training_service._info(self._folder).get("gsd_cm")
        # seen from the same height as the pictures it knows
        self._zoom = gsd / wanted["gsd_cm"] if gsd and wanted["gsd_cm"] else 1.0

    def _load(self, device: str):
        from ultralytics import YOLO

        model = YOLO(str(self._weights))
        model.to(device)
        return model

    def __call__(self, name: str, confidence: float) -> list[Find]:
        import cv2

        picture = _picture(self._folder, name)
        zoom = self._zoom if abs(self._zoom - 1) > 0.05 else 1.0
        if zoom != 1:
            picture = cv2.resize(picture, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_AREA if zoom < 1 else cv2.INTER_CUBIC)
        with _model(f"trained {self._name}", "model", self._load) as model:
            found = _in_parts(picture, lambda part: _finds(model.predict(
                part, imgsz=math.ceil(max(part.shape[:2]) / 32) * 32, conf=confidence, verbose=False,
                retina_masks=True)[0], self.labels))
        for f in found:  # in the pixels of the picture as it was cut
            f.box = f.box / zoom / self._scale
            f.outline = None if f.outline is None else f.outline / zoom / self._scale
        return found


_kept: tuple[Path, Similar] | None = None  # what was learned for the last look, for the next one


def finder(project: Project, how: str, model_name: str | None = None, wish: Wish | None = None) -> Similar | Trained | Typed:
    """`how`: "similar" to what is outlined, "model": one that was trained here,
    or "typed": what somebody wrote (`wish`)."""
    global _kept
    if how == "model":
        return Trained(project, model_name or "")
    if how == "typed":
        from app.services.training_typed import Typed

        return Typed(project, wish)
    kept = _kept
    if kept and kept[0] == project.folder and kept[1].still_right(project):
        return kept[1]
    look = Similar(project)
    _kept = project.folder, look
    return look


def find(project: Project, name: str, look: Similar | Trained | Typed, confidence: float) -> list[Shape]:
    """What `look` finds in one picture, with exact outlines when SAM is there.
    `confidence`: 0 to 1, how sure it must be."""
    finds = [f for f in look(name, confidence) if f.box[2] - f.box[0] >= 2 and f.box[3] - f.box[1] >= 2]
    if finds and not getattr(look, "exact", False) and training_models.ready("sam"):
        _refine(project, name, finds)
    out = []
    for f in sorted(finds, key=lambda f: -f.score):
        if f.outline is None:
            a, b, c, d = f.box
            shape = Shape(f.label, "rectangle", ((a, b), (c, b), (c, d), (a, d)), True, round(f.score, 3))
        else:
            shape = Shape(f.label, "polygon", tuple(map(tuple, f.outline.tolist())), True, round(f.score, 3))
        if shape.area >= SMALLEST_PX:
            out += without_doubles([shape], out, 0.7)
    return out


def _refine(project: Project, name: str, finds: list[Find]) -> None:
    """Gives each find the outline SAM sees in its box."""
    folder, scale = _looked_at(project, None)
    picture = _picture(folder, name)
    size = picture.shape[0] // scale
    groups: dict[tuple, list[Find]] = {}
    for f in finds:
        a, b, c, d = f.box
        side = REFINE_PX if max(c - a, d - b) < REFINE_PX * 0.6 else size
        window = _around((a + c) / 2, (b + d) / 2, side, size)
        x, y, w, h = window
        if a < x or b < y or c > x + w or d > y + h:
            window = 0, 0, size, size
        groups.setdefault(window, []).append(f)
    for window, members in groups.items():
        x, y = window[:2]
        with _model("sam", "sam", _load_sam) as sam:
            sam.look((str(folder), name, window), _cut(picture, scale, window))
            masks = sam.inside((np.array([f.box for f in members]) - (x, y, x, y)) * scale)
        for f, mask in zip(members, masks):
            if mask is None:
                continue
            found = _polygon(mask)
            if found is None:
                continue
            a, b, c, d = f.box
            # SAM sometimes takes the ground for the plant, or a single leaf: then the finder's own outline is better
            if 0.1 * (c - a) * (d - b) <= _area(found) / scale**2 <= 1.3 * (c - a) * (d - b):
                f.outline = found / scale + (x, y)


# ---------------------------------------------------------------------------
# all pictures
# ---------------------------------------------------------------------------


def label_all(project: Project, how: str, confidence: float, model_name: str | None = None, wish: Wish | None = None) -> dict:
    """Looks through every picture that is not finished (the work of a job)."""
    look = finder(project, how, model_name, wish)
    training_jobs.next_step()
    there = project.all_labels()
    todo = [p.name for p in project.pictures if not there[p.name].checked]
    found, with_finds, began = 0, 0, time.monotonic()
    for i, name in enumerate(todo, 1):
        new = project.add_ai(name, find(project, name, look, confidence))
        found += new
        with_finds += new > 0
        training_jobs.report(i, len(todo), "images")
    log.info("training: %s: %d finds in %d of %d pictures, %.1f s", project.group, found, with_finds, len(todo),
             time.monotonic() - began)
    return {"images": len(todo), "found": found, "with_finds": with_finds}


def check_finder(project: Project, how: str, model_name: str | None, wish: Wish | None = None) -> None:
    """A TrainingProblem when `label_all` could not begin."""
    if how != "similar":
        finder(project, how, model_name, wish)
        return
    training_models.need("yoloe")
    if not Similar._choose(project):
        raise TrainingProblem(NO_EXAMPLES)
