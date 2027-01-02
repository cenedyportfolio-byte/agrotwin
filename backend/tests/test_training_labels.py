"""Training OP's labels (training_labels): polygons drawn on the cut pictures.
- a label fits the same picture of every map: the photo, the enhanced photo, NIR
- YOLO, COCO and the JSON files say the same, and only finished pictures count
- what the AI drew waits for a person, and never takes the place of a person's label
- nobody's work is lost when two people, or a person and the AI, save at once
- labels from X-AnyLabeling, LabelMe, YOLO and COCO are read, and what AgroTwin
  doesn't know in them stays
- a label file that can't be read is left as it is
- the pictures a model is tested on are whole patches of the field

Run (from backend/):  python -m tests.test_training_labels
"""

import io
import json
import os
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from tests.training_field import SIDE, WEEDS, cut, orthophoto, raises, weeds_in  # first: it sets AgroTwin's folder

from PIL import Image  # noqa: E402
from shapely.geometry import Polygon  # noqa: E402

from app.services import training_enhance, training_labels, training_service  # noqa: E402
from app.services.training_labels import Changed, Picture, Project, Shape  # noqa: E402
from app.services.training_service import TrainingProblem  # noqa: E402
from app.services.zip_stream import ZipStream  # noqa: E402

SQUARE = Shape("weed", "polygon", ((10, 20), (50, 20), (50, 60), (10, 60)))


def said(project: Project, name: str) -> dict:
    return json.loads((project.folder / "json" / f"{name}.json").read_text(encoding="utf-8"))


def coco_of(project: Project) -> dict:
    training_labels.write_now(project)
    return json.loads((project.folder / "coco.json").read_text())


def test_one_picture(project: Project):
    first, second, third = (p.name for p in project.pictures[:3])
    seen = project.overview()
    assert not seen["started"] and not project.folder.exists()  # looking makes no files
    assert seen["counts"] == {"open": len(project.pictures), "started": 0, "check": 0, "done": 0} and seen["size"] == SIDE
    assert [c["name"] for c in seen["classes"]] == ["weed"]

    labels = project.save(first, [SQUARE], checked=False)
    assert labels.state == "started" and labels.shapes == (SQUARE,)
    file = said(project, first)  # as X-AnyLabeling has it
    assert file["version"].count(".") == 2 and file["shapes"][0]["shape_type"] == "polygon" and file["checked"] is False
    assert file["imageHeight"] == file["imageWidth"] == SIDE and file["imageData"] is None
    assert (project.folder / "json" / file["imagePath"]).resolve().is_file()
    yolo = project.folder / "yolo" / f"{first}.txt"
    assert not yolo.exists() and coco_of(project)["images"] == []  # not finished

    assert project.save(first, [SQUARE], checked=True).state == "done"
    number, *values = yolo.read_text().split()
    assert number == "0" and [round(float(v) * SIDE, 3) for v in values] == [v for point in SQUARE.points for v in point]
    made = coco_of(project)
    (note,), (image,) = made["annotations"], made["images"]
    assert note["bbox"] == [10, 20, 40, 40] and note["area"] == 1600 and note["segmentation"] == [[10, 20, 50, 20, 50, 60, 10, 60]]
    assert image == {"id": 1, "file_name": f"{first}.jpg", "width": SIDE, "height": SIDE} and note["category_id"] == 1

    # a picture without weeds teaches something too; one nobody finished does not
    assert project.save(second, [], checked=True).state == "done"
    assert (project.folder / "yolo" / f"{second}.txt").read_text() == "" and len(coco_of(project)["images"]) == 2
    assert project.save(second, [], checked=False).state == "open"
    assert not (project.folder / "json" / f"{second}.json").exists() and not (project.folder / "yolo" / f"{second}.txt").exists()

    # corners outside are brought to the edge; what has no area is no label
    outside = Shape("weed", "polygon", ((-30, 10), (20, 10), (20, 400)))
    line = Shape("weed", "polygon", ((1, 1), (9, 9), (5, 5)))
    assert project.save(third, [outside, line], False).shapes == (replace(outside, points=((0, 10), (20, 10), (20, SIDE))),)
    assert "5,000 labels" in raises(TrainingProblem, project.save, third, [SQUARE] * 5001, False)
    raises(LookupError, project.save, "another_r001_c001", [SQUARE], False)
    project.save(third, [], False)


def test_two_at_once(project: Project):
    name = project.pictures[0].name
    mine = theirs = project.labels(name).revision
    project.save(name, [SQUARE, replace(SQUARE, points=((100, 100), (120, 100), (120, 120)))], True, theirs)
    raises(Changed, project.save, name, [], True, mine)
    assert len(project.labels(name).shapes) == 2


def test_other_programs(project: Project):
    """What X-AnyLabeling keeps and AgroTwin doesn't show is still there after saving."""
    name = project.pictures[4].name
    circle = {"label": "stone", "points": [[30, 30], [40, 30]], "shape_type": "circle", "group_id": 3}
    turned = {"label": "weed", "points": [[5, 5], [15, 9], [11, 19], [1, 15]], "shape_type": "rotation", "direction": 0.4,
              "attributes": {"age": "young"}, "flags": {"seen": True}, "group_id": 7, "score": None}
    (project.folder / "json" / f"{name}.json").write_text(json.dumps({
        "version": "5.5.0", "flags": {}, "shapes": [circle, turned], "imageHeight": SIDE, "imageWidth": SIDE}))
    labels = project.labels(name)
    assert labels.state == "started" and len(labels.others) == 1 and labels.shapes[0].type == "polygon"
    project.save(name, [*labels.shapes, SQUARE], True)
    shapes = said(project, name)["shapes"]
    assert circle in shapes and len(shapes) == 3
    kept = next(s for s in shapes if s["shape_type"] == "rotation")
    assert {k: kept[k] for k in turned} == turned and "stone" not in [c["name"] for c in project.classes()]

    # labels made on the picture at twice its size, and LabelMe's boxes with two corners
    found = training_labels.from_json({"imageWidth": SIDE * 2, "shapes": [
        {"label": "weed", "points": [[20, 40], [100, 120]], "shape_type": "rectangle"}]}, SIDE)
    assert found.shapes == (Shape("weed", "rectangle", ((10, 20), (50, 20), (50, 60), (10, 60))),)
    (project.folder / "json" / f"{name}.json").unlink()
    project.save(name, [], False)


def test_unreadable(project: Project):
    """A label file that can't be read is no reason to stop. But it is not taken
    for an image without labels: nothing is written over what may be in it."""
    name = project.pictures[4].name
    project.save(name, [SQUARE], True)
    path, yolo = project.folder / "json" / f"{name}.json", project.folder / "yolo" / f"{name}.txt"
    good, lines = path.read_text(), yolo.read_text()
    weed = {"name": "weed", "color": "#ff2bd6", "was": "weed"}

    def left_alone():
        before, labels = path.read_bytes(), project.labels(name)
        assert labels.broken and labels.shapes == () and project.overview()["images"][4]["state"] == "open"
        assert str(path) in raises(TrainingProblem, project.save, name, [SQUARE], True)
        assert str(path) in raises(TrainingProblem, project.save, name, [], False, labels.revision)
        assert str(path) in raises(TrainingProblem, project.set_classes, [{"name": "soybean", "color": "#00e5ff", "was": None}, weed])
        assert project.add_ai(name, [SQUARE]) == 0 and project.finish([name]) == 0 and project.drop_ai() == 0
        assert path.read_bytes() == before and yolo.read_text() == lines

    path.write_text(good[:60])  # another program is writing it, or somebody damaged it
    left_alone()
    path.write_text(good)
    assert project.labels(name).shapes == (SQUARE,) and project.overview()["images"][4]["state"] == "done"

    def refused(file, *args, **more):
        if Path(file) == path:
            raise PermissionError("another program has it open")
        return open(file, *args, **more)

    training_labels._read.cache_clear()
    training_labels.open = refused  # this is found before Python's own
    try:
        left_alone()
    finally:
        del training_labels.open
    assert project.labels(name).shapes == (SQUARE,)  # that it failed is not remembered

    # a file that is being saved has another name for a moment, which is gone when its time is asked for
    listed = os.scandir
    os.scandir = lambda folder: [*listed(folder), SimpleNamespace(name=".x.txt.ab12", stat=lambda: Path(folder, "gone").stat())]
    try:
        assert project.overview()["images"][4]["state"] == "done"
    finally:
        os.scandir = listed
    project.save(name, [], False)


def test_classes(project: Project):
    first = project.pictures[0].name
    before = project.labels(first).shapes
    project.set_classes([{"name": "weed", "color": "#FF2BD6", "was": "weed"}, {"name": " palmer  amaranth ", "color": "#00e5ff", "was": None}])
    assert [c["name"] for c in project.classes()] == ["weed", "palmer amaranth"]
    project.save(first, [before[0], replace(before[1], label="palmer amaranth")], True)
    yolo = project.folder / "yolo" / f"{first}.txt"
    assert [line.split()[0] for line in yolo.read_text().splitlines()] == ["0", "1"]
    # a new order and a new name: all files follow
    project.set_classes([{"name": "palmer", "color": "#00e5ff", "was": "palmer amaranth"}, {"name": "weed", "color": "#ff2bd6", "was": "weed"}])
    assert [s.label for s in project.labels(first).shapes] == ["weed", "palmer"]
    assert [line.split()[0] for line in yolo.read_text().splitlines()] == ["1", "0"]
    assert (project.folder / "classes.txt").read_text() == "palmer\nweed\n"
    assert [c["name"] for c in coco_of(project)["categories"]] == ["palmer", "weed"]
    weed = {"name": "weed", "color": "#ff2bd6", "was": "weed"}
    assert "in use" in raises(TrainingProblem, project.set_classes, [weed])
    assert "same name" in raises(TrainingProblem, project.set_classes, [weed, {"name": "Weed", "color": "#00e5ff", "was": "palmer"}])
    assert "meanwhile" in raises(TrainingProblem, project.set_classes, [weed, {"name": "x", "color": "#00e5ff", "was": "gone"}])
    assert "one class" in raises(TrainingProblem, project.set_classes, [])
    assert "colour" in raises(TrainingProblem, project.set_classes, [{**weed, "color": "red"}])
    project.save(first, before, True)
    project.set_classes([weed])
    assert [line.split()[0] for line in yolo.read_text().splitlines()] == ["0", "0"]


def test_with_ai(project: Project):
    by_hand, unseen, finished = (p.name for p in project.pictures[5:8])
    near = Shape("weed", "polygon", ((12, 22), (52, 22), (52, 58), (12, 58)), True, 0.8)
    far = Shape("weed", "polygon", ((150, 150), (190, 150), (170, 190)), True, 0.6)
    project.save(by_hand, [SQUARE], False)
    project.save(finished, [], True)
    assert project.add_ai(by_hand, [near, far]) == 1  # the other one is labelled already
    assert project.labels(by_hand).shapes == (SQUARE, far) and project.labels(by_hand).state == "check"
    assert project.add_ai(unseen, [near, far]) == 2 and project.add_ai(finished, [near]) == 0
    assert said(project, unseen)["shapes"][0]["flags"] == {"ai": True} and said(project, unseen)["shapes"][0]["score"] == 0.8
    assert not (project.folder / "yolo" / f"{unseen}.txt").exists()
    # a second look takes the place of the first one
    assert project.add_ai(by_hand, [replace(far, score=0.9)]) == 1 and project.labels(by_hand).shapes[1].score == 0.9
    assert project.add_ai(by_hand, []) == 0 and project.labels(by_hand).shapes == (SQUARE,)
    project.add_ai(by_hand, [far])
    assert project.finish() == 0  # nobody has looked at what the AI drew
    assert project.drop_ai() == 3
    assert project.labels(by_hand).state == "started" and project.labels(unseen).state == "open"
    assert project.finish([unseen]) == 0 and project.finish() == 1 and project.labels(by_hand).state == "done"
    for name in (by_hand, finished):
        project.save(name, [], False)


def label_all(project: Project) -> int:
    """What a person would have done with the whole field."""
    return sum(len(project.save(p.name, weeds_in(p), True).shapes) for p in project.pictures)


def test_every_map(project: Project):
    """One label file fits the photo, NIR and the enhanced photo."""
    training_enhance.make(project.root, project.group, "bicubic", 2)
    project = Project(project.root, project.group)
    assert [(s["title"], s["scale"], s["format"]) for s in project.shown()] == [
        ("RGB", 1, "jpg"), ("RGB, Normal enlarging 2×", 2, "jpg"), ("NIR", 1, "jpg")]
    count = label_all(project)
    assert count >= len(WEEDS)
    for name, *shape in project.on_map()["shapes"]:  # each lies on a weed of the map
        ai, *numbers = shape
        x, y = sum(numbers[::2]) / 40, sum(numbers[1::2]) / 40
        assert name == ai == 0 and min((x - a) ** 2 + (y - b) ** 2 for a, b, _ in WEEDS) < 4

    boxes, kept = {}, {}
    for shown in project.shown():
        files = training_labels.dataset(project, shown["name"])
        names = [name for name, _ in files]
        assert len(set(names)) == len(names) and {name.split("/")[0] for name in names} == {f"{project.group}_dataset"}
        content = {name.split("/", 1)[1]: data.read_bytes() if isinstance(data, Path) else data for name, data in files}
        kept[shown["name"]] = {name: data for name, data in content.items() if name.startswith("labels/")}
        found = []
        for part in ("train", "val"):
            told = json.loads(content[f"annotations/instances_{part}.json"])
            stems = {Path(name).stem for name in content if name.startswith(f"images/{part}/")}
            assert stems == {Path(name).stem for name in content if name.startswith(f"labels/{part}/")} == {
                Path(i["file_name"]).stem for i in told["images"]} and stems
            for image in told["images"]:
                with Image.open(io.BytesIO(content[f"images/{part}/{image['file_name']}"])) as picture:
                    assert picture.size == (image["width"], image["height"]) == (SIDE * shown["scale"],) * 2
            for note in told["annotations"]:
                outline = Polygon(list(zip(note["segmentation"][0][::2], note["segmentation"][0][1::2])))
                assert abs(outline.area - note["area"]) < 0.1 * shown["scale"] ** 2
                found.append([round(v / shown["scale"], 1) for v in note["bbox"]])
        boxes[shown["name"]] = sorted(found)
        assert len(found) == count
    assert len({json.dumps(b) for b in boxes.values()}) == 1 and all(k == next(iter(kept.values())) for k in kept.values())

    # the ZIP of it opens, and is as long as it said
    files = training_labels.dataset(project, project.shown()[0]["name"], boxes=True)
    stream = ZipStream(files, hold_open=False)
    raw = b"".join(stream)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert len(raw) == stream.size and archive.testzip() is None and len(archive.namelist()) == len(files)
        lines = [line for name in archive.namelist() if "/labels/" in name for line in archive.read(name).decode().splitlines()]
        assert len(lines) == count and {len(line.split()) for line in lines} == {5}
        assert "yolo detect" in archive.read(f"{project.group}_dataset/data.yaml").decode()
    assert "no such set" in raises(TrainingProblem, training_labels.dataset, project, "North_RGB2")
    assert {name.split("/")[1] for name, _ in training_labels.own_files(project)} == {
        "json", "yolo", "coco.json", "classes.txt", "project.json", "README.txt"}
    return project


def test_split():
    field = [Picture(f"r{r:03d}_c{c:03d}", r, c, 0, 0) for r in range(1, 16) for c in range(1, 16)]
    test = training_labels.split(field, 20)
    assert 0.15 * len(field) <= len(test) <= 0.27 * len(field) and test == training_labels.split(field, 20)
    patches = {((p.row - 1) // 3, (p.column - 1) // 3) for p in field if p.name in test}
    assert len(test) == 9 * len(patches)  # whole ones
    plants = {p.name for p in field if p.row in (2, 9) and p.column % 4 == 0}
    assert 1 <= len(training_labels.split(field, 20, plants) & plants) < len(plants)
    assert training_labels.split(field, 0) == training_labels.split(field[:1], 20) == set()
    near = field[:3]  # all in one patch: some of them still
    assert 0 < len(training_labels.split(near, 20, {p.name for p in near})) < 3


def test_bring_in(project: Project):
    """Everything AgroTwin gives away can be brought in again, and what others write too."""
    there = {name: labels.shapes for name, labels in project.all_labels().items()}
    again = lambda: {name: labels.shapes for name, labels in project.all_labels().items()}  # noqa: E731
    own = [(name, path.read_bytes()) for name, path in training_labels.own_files(project)]
    enhanced = next(s["name"] for s in project.shown() if s["scale"] == 2)
    given = [(name, data.read_bytes() if isinstance(data, Path) else data) for name, data in training_labels.dataset(project, enhanced)]
    with_labels = sum(1 for shapes in there.values() if shapes)

    def same(now: dict, off: float) -> bool:
        return all(len(now[name]) == len(shapes) and all(
            Polygon(a.points).symmetric_difference(Polygon(b.points)).area <= off * a.area
            for a, b in zip(sorted(shapes, key=lambda s: s.box), sorted(now[name], key=lambda s: s.box)))
            for name, shapes in there.items())

    def empty() -> Project:
        for name in there:
            project.save(name, [], False)
        return project

    def picked(files, *ends):
        return [(name, data) for name, data in files if name.endswith(ends)]

    for files, off in ((picked(own, ".json"), 0), (picked(own, ".txt"), 0.002), (picked(own, "coco.json"), 0),
                       (picked(given, "instances_train.json", "instances_val.json"), 0.001),
                       ([(n, d) for n, d in given if "/json/" in n], 0.001)):
        found = training_labels.bring_in(empty(), files)
        assert same(again(), off) and found["shapes"] == sum(map(len, there.values())) and found["unknown"] == 0, (files[0][0], found)
        assert all(labels.checked for labels in project.all_labels().values())
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for name, data in own:
            z.writestr(name, data)
    assert training_labels.bring_in(empty(), [("labels.zip", archive.getvalue())])["images"] == len(there) and same(again(), 0.002)

    # boxes, other class numbers, pictures of somebody else
    a, b = [name for name, shapes in there.items() if not shapes][:2]
    empty()
    project.save(b, [SQUARE], True)
    found = training_labels.bring_in(project, [
        ("x\\classes.txt", b"soybean\nweed\n"), (f"x\\{a}.txt", b"1 0.5 0.5 0.25 0.125\n1 0.5 0.5 0.25 0.125 0.77\n"),
        (f"x\\{b}.txt", b"0 0.1 0.1 0.2 0.1 0.2 0.2\n"), ("x\\other_r001_c001.txt", b"0 0.5 0.5 0.1 0.1\n"), ("x\\README.txt", b"1 file\n")])
    assert found == {"images": 1, "kept": 1, "unknown": 1, "shapes": 2}
    (one, two), box = project.labels(a).shapes, (96.0, 112.0, 160.0, 144.0)
    assert one.box == two.box == box and one.type == "rectangle" and one.label == "weed" and project.labels(b).shapes == (SQUARE,)
    found = training_labels.bring_in(project, [("classes.txt", b"soybean\n"), (f"{b}.txt", b"0 0.1 0.1 0.2 0.1 0.2 0.2\n")], replace_mine=True)
    assert found["images"] == 1 and project.labels(b).shapes[0].label == "soybean"
    assert [c["name"] for c in project.classes()] == ["weed", "soybean"]
    assert "classes.txt" in raises(TrainingProblem, training_labels.bring_in, project, [(f"{a}.txt", b"7 0.5 0.5 0.1 0.1")], True)
    assert "can't be read" in raises(TrainingProblem, training_labels.bring_in, project, [(f"{a}.json", b"{")])
    assert "None of these" in raises(TrainingProblem, training_labels.bring_in, project, [("holiday.json", b'{"shapes": []}')])
    assert "ZIP" in raises(TrainingProblem, training_labels.bring_in, project, [("a.zip", b"no zip")])
    empty()
    project.set_classes([{"name": "weed", "color": "#ff2bd6", "was": "weed"}])


def test_pictures_cut_again(source):
    """The labels stay when the pictures are deleted, and belong to them again when the same are cut again."""
    project = Project(source.root, source.label)
    name = project.pictures[0].name
    project.save(name, [SQUARE], True)
    for folder, _ in project.sets:
        assert training_service.delete(folder) == 0
    raises(LookupError, Project, source.root, source.label)
    assert training_labels.groups(source.root) == [] and (project.folder / "json" / f"{name}.json").is_file()
    project = cut(source, "jpg")
    assert project.labels(name).shapes == (SQUARE,) and training_labels.groups(source.root) == [source.label]


def main():
    source = orthophoto("North")
    project = cut(source)
    test_one_picture(project)
    test_two_at_once(project)
    test_other_programs(project)
    test_unreadable(project)
    test_classes(project)
    test_with_ai(project)
    project = test_every_map(project)
    test_split()
    test_bring_in(project)
    test_pictures_cut_again(source)
    print("training labels: all checks passed")


if __name__ == "__main__":
    main()
