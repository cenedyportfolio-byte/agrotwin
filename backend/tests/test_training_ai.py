"""The AI that helps to label (training_ai), with stand-ins for the networks
that find the dark green of the test field's weeds by its colour:
- an outline lies where the plant is, also in an enlarged picture
- a click without AI gives the green around it
- large pictures are looked at in parts, and a plant in two parts counts once
- finds that look like the crop lose their sureness
- a run over all pictures leaves finished ones and a person's labels alone
- a model trained here gets the kind of pictures it knows, seen from the same height
- a full graphics card is said in words, and the models leave it after a while,
  also those that refer to themselves
- YOLOE is told what to look for only when that changes: each time costs memory

Run (from backend/):  python -m tests.test_training_ai
"""

import json
import time
import weakref
from types import SimpleNamespace

from tests.training_field import GSD, SIDE, cut, orthophoto, raises, weeds_in  # first: it sets AgroTwin's folder

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from shapely.geometry import Point, Polygon  # noqa: E402

from app.services import training_ai as ai  # noqa: E402
from app.services import training_enhance, training_jobs, training_learn, training_models  # noqa: E402
from app.services.training_labels import Project, Shape  # noqa: E402
from app.services.training_service import TrainingProblem  # noqa: E402

looked: list[tuple[int, int]] = []  # the sizes of the pictures the stand-ins were shown


def dark_green(picture: np.ndarray) -> np.ndarray:
    b, g, r = (picture[..., i].astype(int) for i in range(3))
    return ((g > 1.35 * r) & (g > 1.3 * b) & (g < 125)).astype(np.uint8)


class Tensor(np.ndarray):
    def cpu(self):
        return self

    def numpy(self):
        return np.asarray(self)


def tensor(values) -> Tensor:
    return np.asarray(values).view(Tensor)


class Detector:
    """In the place of YOLO."""

    def predict(self, picture, conf: float, **_):
        looked.append(picture.shape[:2])
        count, parts, stats, _ = cv2.connectedComponentsWithStats(cv2.medianBlur(dark_green(picture), 5))
        found = [i for i in range(1, count) if stats[i, 4] > 60]
        boxes = [(x, y, x + w, y + h) for x, y, w, h, _ in stats[found]]
        sure = [min(0.9, 0.3 + size / 2000) for size in stats[found][:, 4]]
        keep = [i for i, s in enumerate(sure) if s >= conf]
        return [SimpleNamespace(
            boxes=None if not keep else Rows(tensor([boxes[i] for i in keep]), tensor([sure[i] for i in keep]), tensor([0.0] * len(keep))),
            masks=None if not keep else SimpleNamespace(data=tensor([parts == found[i] for i in keep])))]


class Rows(SimpleNamespace):
    def __init__(self, xyxy, conf, cls):
        super().__init__(xyxy=xyxy, conf=conf, cls=cls)

    def __len__(self):
        return len(self.conf)


class Sam:
    """In the place of SAM: the dark green at a place, or in a box."""

    def look(self, key, picture):
        looked.append(picture.shape[:2])
        self.parts = cv2.connectedComponents(cv2.medianBlur(dark_green(picture), 5))[1]

    def at(self, points, kinds, box=None):
        x, y = points[kinds.index(1)].astype(int)
        whole = self.parts == self.parts[y, x]
        leaf = whole & (np.hypot(*(np.indices(whole.shape) - np.array([y, x])[:, None, None])) < 4)
        patch = np.zeros(whole.shape, bool)
        patch[1:-1, 1:-1] = True
        # a single click can mean several things
        return [(leaf, 0.3), (whole, 0.8), (patch, 0.1)] if len(kinds) == 1 else [(whole, 0.9)]

    def inside(self, boxes):
        out = []
        for a, b, c, d in boxes.astype(int):
            mask = np.zeros(self.parts.shape, bool)
            mask[max(0, b):d, max(0, a):c] = self.parts[max(0, b):d, max(0, a):c] > 0
            out.append(mask)
        return out


def alike(one, other) -> float:
    a, b = Polygon(one), Polygon(other)
    return a.intersection(b).area / a.union(b).area


def match(found: list[Shape], wanted: list[Shape], least: float = 0.75) -> bool:
    return len(found) == len(wanted) and all(max(alike(f.points, w.points) for f in found) > least for w in wanted)


def test_geometry():
    for size in (200, 1024, 1280, 1281, 2048, 3000, 5000):
        there = ai.parts(size)
        assert there[0][0] == 0 and sum(there[-1]) == size and all(n <= 1280 for _, n in there)
        assert all(b <= a + n - ai.LOOK_OVERLAP for (a, n), (b, _) in zip(there, there[1:])), size
    assert ai.parts(1280) == [(0, 1280)] and len(ai.parts(2048)) == 3

    square = np.zeros((60, 80), bool)
    square[20:32, 30:50] = True
    outline = ai._polygon(square)
    edges = np.array([(30, 20), (30, 32), (50, 20), (50, 32)])  # the pixels' edges, not their middles
    assert np.abs(np.array(sorted(map(tuple, outline))) - edges).max() <= 0.125
    square[5:12, 5:12] = True
    assert ai._area(ai._polygon(square)) > 230 and ai._area(ai._polygon(square, (7, 7))) < 60  # the largest, or the one meant
    few = np.zeros((60, 80), bool)
    few[3:5, 3:7] = True
    assert ai._polygon(few) is None
    y, x = np.indices((200, 200))
    disc = np.hypot(x - 100, y - 90) < 40
    outline = ai._polygon(disc)
    assert abs(ai._area(outline) / disc.sum() - 1) < 0.04 and len(outline) < 40  # few corners, close to the edge

    def find(a, b, c, d, score):
        return ai.Find(np.array([a, b, c, d], float), score, "weed", None)

    once = ai._once([find(0, 0, 50, 50, 0.5), find(2, 2, 51, 51, 0.8), find(10, 10, 20, 20, 0.7), find(48, 0, 90, 40, 0.6)])
    assert [f.score for f in once] == [0.8, 0.6]

    def box(size):
        return np.array([(0, 0), (size, 0), (size, size), (0, size)], float)

    small, middle, double, large = box(10), box(20), box(20.5), box(50)
    order, best, cut = ai._in_order([(middle, True), (double, True), (large, False), (small, True)])
    assert [ai._area(o) for o in order] == [100, 400] and best == 1 and not cut  # the surest first; no doubles; only whole ones
    assert ai._in_order([(large, False), (middle, True)])[1:] == (0, False)
    order, best, cut = ai._in_order([(large, False), (small, False)])
    assert len(order) == 1 and order[0] is large and cut and ai._in_order([]) == ([], 0, False)


def test_click_without_ai(project: Project):
    picture = project.pictures[0]
    weed = weeds_in(picture)[0]
    middle = Polygon(weed.points).centroid
    found = ai.outline(project, picture.name, [(middle.x, middle.y, 1)])
    assert found["by"] == "colour" and alike(found["outlines"][found["best"]], weed.points) > 0.8
    a, b, c, d = weed.box
    boxed = ai.outline(project, picture.name, [], (a - 4, b - 4, c + 4, d + 4))
    assert len(boxed["outlines"]) == 1 and alike(boxed["outlines"][0], weed.points) > 0.8
    less = ai.outline(project, picture.name, [(middle.x, middle.y, 1), (c - 4, middle.y, 0)])
    assert not Polygon(less["outlines"][less["best"]]).contains(Point(c - 4, middle.y))
    soil = ai.outline(project, picture.name, [(3, 250, 1)])  # no leaf there: what looks the same
    assert all(0 <= v <= SIDE for o in soil["outlines"] for point in o for v in point)
    raises(TrainingProblem, ai.outline, project, picture.name, [])
    raises(LookupError, ai.outline, project, "nothing", [(5, 5, 1)])


def test_click_with_sam(project: Project, larger: str):
    """The places are the picture's own, whatever size it is looked at in."""
    real = ai._load_sam, training_models.ready
    ai._load_sam, training_models.ready = lambda _: Sam(), lambda model: model == "sam"
    try:
        picture = project.pictures[1]
        weed = weeds_in(picture)[0]
        x, y = (round(v) for v in Polygon(weed.points).centroid.coords[0])
        for shown in (None, larger):
            looked.clear()
            found = ai.outline(project, picture.name, [(x, y, 1)], set_name=shown)
            assert found["by"] == "sam" and looked[0][0] == SIDE * (2 if shown else 1)
            sizes = [ai._area(np.array(o)) for o in found["outlines"]]
            assert len(sizes) == 3 and sizes == sorted(sizes) and found["best"] == 1  # the one SAM is surest of
            assert alike(found["outlines"][1], weed.points) > 0.8
            more = ai.outline(project, picture.name, [(x, y, 1), (5, 5, 0)], set_name=shown)
            assert len(more["outlines"]) == 1 and alike(more["outlines"][0], weed.points) > 0.8
        assert ai.outline(project, picture.name, [(x, y, 1)], with_ai=False)["by"] == "colour"
    finally:
        ai._load_sam, training_models.ready = real
        ai.free()


def test_leaves(project: Project):
    """YOLOE can't tell a weed from the crop; their leaves can."""
    pictures = [p for p in project.pictures if weeds_in(p)]
    folder = project.photos()
    leaves = ai._Leaves(folder, [(p.name, weeds_in(p)) for p in pictures[:3]], [])
    picture = ai._picture(folder, pictures[4].name)
    weed = weeds_in(pictures[4])[0]
    b, g, r = (picture[..., i].astype(int) for i in range(3))
    crop = cv2.medianBlur(((g > 140) & (g > 1.25 * r)).astype(np.uint8), 3)
    _, _, stats, _ = cv2.connectedComponentsWithStats(crop)
    x, y, w, h = stats[1:][stats[1:, 4].argmax()][:4]
    finds = [ai.Find(np.array(weed.box), 0.8, "weed", np.array(weed.points)), ai.Find(np.array([x, y, x + w, y + h], float), 0.8, "weed", None),
             ai.Find(np.array([x, y, x + w, y + h], float), 0.8, "another class", None)]
    leaves.weigh(picture, finds)
    assert finds[0].score > 0.75 and finds[1].score < 0.1 and finds[2].score == 0.8, [f.score for f in finds]


def test_examples(project: Project):
    """The AI learns from what a person drew or looked at, never from what it drew itself."""
    names = [p.name for p in project.pictures if weeds_in(p)]
    shapes = {p.name: weeds_in(p) for p in project.pictures}
    by_ai = [Shape(s.label, s.type, s.points, True, 0.7) for s in shapes[names[0]]]
    project.save(names[0], by_ai, False)
    assert ai.Similar._choose(project) == []
    project.save(names[0], by_ai, True)  # somebody looked at it
    project.save(names[1], [*shapes[names[1]], Shape("grass", "polygon", ((1, 1), (20, 1), (20, 20)))], False)
    project.save(names[2], [], True)
    chosen = ai.Similar._choose(project)
    assert [name for name, _ in chosen][0] == names[1] and len(chosen) == 2
    assert ai.Similar._without(project) == [names[2]]
    for name in names[:3]:
        project.save(name, [], False)


def model(name: str, **pictures) -> None:
    folder = training_models.folder() / name
    folder.mkdir()
    (folder / training_learn.WEIGHTS).write_bytes(b"-")
    (folder / training_learn.ABOUT).write_text(json.dumps({"classes": ["weed"], "made_at": "2027-01-02", "pictures": {
        "layer": "RGB", "method": None, "scale": 1, "title": "Photos", "gsd_cm": GSD * 100, **pictures}}))


def test_all_pictures(project: Project):
    """A run of the model over all pictures."""
    weeds = {p.name: weeds_in(p) for p in project.pictures}
    done, mine, theirs = [name for name, there in weeds.items() if there][:3]
    project.save(done, [], True)  # a person says: nothing in it
    other = Shape("grass", "polygon", tuple((round(x + 3, 2), round(y + 1, 2)) for x, y in weeds[mine][0].points))  # drawn by hand, a little off
    project.save(mine, [other], False)
    project.save(theirs, [Shape("weed", "polygon", ((0, 0), (9, 0), (9, 9)), True, 0.4)], False)  # found in an earlier run
    model("weeds")
    for _ in range(2):  # the second time changes nothing
        result = ai.label_all(project, "model", 0.3, "weeds")
        there = project.all_labels()
        assert there[done].checked and not there[done].shapes
        assert there[mine].shapes[0] == other and not [s for s in there[mine].shapes if s.ai and alike(s.points, other.points) > 0.5]
        assert match(list(there[theirs].shapes), weeds[theirs])
        whole = [name for name in weeds if name not in (done, mine)]
        for name in whole:
            found = there[name].shapes
            assert all(s.ai and 0.3 <= s.score <= 1 and s.label == "weed" for s in found)
            assert all(any(alike(f.points, w.points) > 0.75 for f in found) for w in weeds[name])
        assert result["images"] == len(weeds) - 1 and result["found"] == sum(len(there[n].shapes) for n in whole) + len(there[mine].shapes) - 1
        assert result["with_finds"] == sum(any(s.ai for s in labels.shapes) for labels in there.values())
    assert ai.label_all(project, "model", 0.99, "weeds")["found"] == 0  # not sure enough: and the earlier ones are gone
    assert not any(s.ai for labels in project.all_labels().values() for s in labels.shapes)
    for name in (done, mine):
        project.save(name, [], False)


def test_right_pictures(project: Project, larger: str):
    picture = next(p for p in project.pictures if len(weeds_in(p)) == 1)
    wanted = weeds_in(picture)
    # the enlarged pictures: shown at 512, found in the picture's own 256
    model("larger", method="bicubic", scale=2, title="Normal enlarging 2×", gsd_cm=GSD * 50)
    looked.clear()
    found = ai.find(project, picture.name, ai.finder(project, "model", "larger"), 0.3)
    assert looked == [(SIDE * 2, SIDE * 2)] and match(found, wanted)
    # a model that knows pictures from half as high: these are shown to it twice as large
    model("lower", gsd_cm=GSD * 50)
    looked.clear()
    assert match(ai.find(project, picture.name, ai.finder(project, "model", "lower"), 0.3), wanted) and looked == [(SIDE * 2, SIDE * 2)]
    # from 15 times as low: in parts, and each plant once
    model("lowest", gsd_cm=GSD * 100 / 10)
    looked.clear()
    found = ai.find(project, picture.name, ai.finder(project, "model", "lowest"), 0.3)
    assert len(looked) == len(ai.parts(SIDE * 10)) ** 2 > 1 and all(max(s) <= 1280 for s in looked) and match(found, wanted)
    model("nir", layer="NIR", title="NIR")
    ai.finder(project, "model", "nir")  # these pictures have that band too
    model("x4", method="localsr", scale=4, title="LocalSR (AI) 4×")
    assert "was trained on other images (LocalSR (AI) 4×)" in raises(TrainingProblem, ai.finder, project, "model", "x4")
    assert "no such model" in raises(TrainingProblem, ai.check_finder, project, "model", "../weeds")


def test_refined(project: Project):
    """SAM draws the exact outline of a find, but not when it takes the ground for the plant."""
    picture = next(p for p in project.pictures if len(weeds_in(p)) == 1)
    (weed,) = weeds_in(picture)
    a, b, c, d = weed.box
    rough = np.array([(a - 2, b - 2), (c + 2, b - 2), (c + 2, d + 2), (a - 2, d + 2)])

    def look(_name, _confidence):
        return [ai.Find(np.array([a - 2, b - 2, c + 2, d + 2]), 0.8, "weed", rough)]

    class Ground(Sam):
        def inside(self, boxes):
            return [np.ones(self.parts.shape, bool)] * len(boxes)

    real = ai._load_sam, training_models.ready
    try:
        (found,) = ai.find(project, picture.name, look, 0.3)  # without SAM: as the finder saw it
        assert alike(found.points, rough) > 0.999
        training_models.ready = lambda model: model == "sam"
        ai._load_sam = lambda _: Sam()
        (found,) = ai.find(project, picture.name, look, 0.3)
        assert alike(found.points, weed.points) > 0.8 and found.type == "polygon" and found.ai and found.score == 0.8
        ai.free()
        ai._load_sam = lambda _: Ground()
        (found,) = ai.find(project, picture.name, look, 0.3)
        assert alike(found.points, rough) > 0.999
    finally:
        ai._load_sam, training_models.ready = real
        ai.free()


def test_memory():
    class OutOfMemoryError(Exception):  # as torch names it
        pass

    def full(_device):
        raise OutOfMemoryError

    loads = []
    keep, ai.KEEP_LOADED_S = ai.KEEP_LOADED_S, 0.1
    try:
        for _ in range(2):
            with ai._model("x", "sam", lambda device: loads.append(device) or "a model") as loaded:
                assert loaded == "a model"
        assert len(loads) == 1 and "x" in ai._loaded  # kept for the next click
        time.sleep(0.4)
        assert not ai._loaded
        assert ai.free in training_jobs.give_back  # and at once when a flight's map needs the card

        # on the processor while a flight's map is made or the card is full, and back on the card after that
        ai.KEEP_LOADED_S, loads[:] = 30, []
        room, flight = training_jobs.gpu_room, training_jobs.flight_on_gpu
        try:
            for free, busy in ((10**10, "a map"), (10**10, "a map"), (10**8, None), (10**10, None), (0, "a map")):
                training_jobs.gpu_room, training_jobs.flight_on_gpu = lambda: free, lambda: busy
                with ai._model("x", "sam", lambda device: loads.append(device) or "a model"):
                    pass
            assert loads == ["cpu", "cuda"]
        finally:
            training_jobs.gpu_room, training_jobs.flight_on_gpu = room, flight

        def use():
            with ai._model("y", "sam", full):
                pass

        assert "no memory left" in raises(TrainingProblem, use) and not ai._loaded

        class Network:  # as Ultralytics' are
            def __init__(self):
                self.me = self

        with ai._model("z", "sam", lambda _device: Network()) as network:
            there = weakref.ref(network)
        del network
        assert there() is not None
        ai.free()
        assert there() is None
    finally:
        ai.KEEP_LOADED_S = keep


def test_told_once():
    told = []
    yoloe = SimpleNamespace(set_classes=lambda things, _meaning: told.append(things[0]))
    weeds, grass = tensor([1.0]), tensor([2.0])
    for things, meaning in ((["weed"], weeds), (["weed"], weeds), (["grass"], grass), (["weed"], weeds)):
        ai.look_for(yoloe, things, meaning)
    assert told == ["weed", "grass", "weed"]


def main():
    test_geometry()
    test_memory()
    test_told_once()
    project = cut(orthophoto("North"))
    training_enhance.make(project.root, project.group, "bicubic", 2)
    project = Project(project.root, project.group)
    larger = next(s["name"] for s in project.shown() if s["scale"] == 2)
    test_click_without_ai(project)
    test_click_with_sam(project, larger)
    test_leaves(project)
    test_examples(project)
    ai.Trained._load = lambda self, device: Detector()
    test_all_pictures(project)
    test_right_pictures(project, larger)
    test_refined(project)
    ai.free()
    print("training ai: all checks passed")


if __name__ == "__main__":
    main()
