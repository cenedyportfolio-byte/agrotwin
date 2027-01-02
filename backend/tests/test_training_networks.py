"""Training OP with the real AI models: enhancing photos and bands, an outline
from a click, looking for more of the same and for what somebody types, and
training a small model. It needs their files (the page "AI models" fetches them)
and takes some minutes; what is not on this computer is left out. Nothing is
downloaded, and no flight is touched.

Run (from backend/):  python -m tests.test_training_networks
Files in another folder:  AGROTWIN_TEST_MODELS=<folder> python -m tests.test_training_networks
The models in Ollama too:  AGROTWIN_TEST_OLLAMA=http://127.0.0.1:11434 python -m tests.test_training_networks
"""

import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import AGROTWIN_ROOT  # noqa: E402

FILES = Path(os.environ.get("AGROTWIN_TEST_MODELS") or Path(os.environ.get("AGROTWIN_DATA_DIR") or AGROTWIN_ROOT / "data") / "models" / "training")
for name in [n for n in sys.modules if n.split(".")[0] in ("app", "tests")]:
    del sys.modules[name]  # the settings are read again, with the test's own folder

from tests.training_field import SIDE, cut, orthophoto, weeds_in  # noqa: E402

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from shapely.geometry import Polygon  # noqa: E402

from app.services import (  # noqa: E402
    gpu,
    ollama,
    training_ai,
    training_enhance,
    training_jobs,
    training_learn,
    training_models,
    training_typed,
)
from app.services.training_labels import Project  # noqa: E402
from app.services.training_upscale import Enlarger  # noqa: E402

left_out: list[str] = []


def there(*models: str) -> bool:
    missing = [training_models.CATALOGUE[m].name for m in models if not training_models.ready(m)]
    left_out.extend(m for m in missing if m not in left_out)
    return not missing


def alike(one, other) -> float:
    a, b = Polygon(one).buffer(0), Polygon(other).buffer(0)
    return a.intersection(b).area / a.union(b).area


def test_enlarged(project: Project):
    """Larger and clearer, and still the same picture."""
    picture = training_ai._picture(project.photos(), project.pictures[0].name)[..., ::-1]
    small = cv2.resize(picture, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    for method in ("localsr", "realesrgan"):
        if not there(method) or (method == "realesrgan" and gpu.cuda_torch() is None):
            continue
        for scale in (2, 4):
            began = time.monotonic()
            with Enlarger(method, scale) as enlarger:
                large = enlarger(small)
            assert large.shape == (small.shape[0] * scale, small.shape[1] * scale, 3) and large.dtype == np.uint8
            back = cv2.resize(large, small.shape[1::-1], interpolation=cv2.INTER_AREA).astype(float)
            # the colours may move by a little, and nothing is shifted
            moved = cv2.phaseCorrelate(*(cv2.cvtColor(p.astype(np.float32), cv2.COLOR_RGB2GRAY) for p in (small, back)))[0]
            assert abs(back - small).mean() < 8 and max(map(abs, moved)) < 0.1, (method, scale, abs(back - small).mean(), moved)
            print(f"  {method} {scale}x: {time.monotonic() - began:.1f} s, off by {abs(back - small).mean():.1f} of 255")


def test_values(project: Project):
    """A band: every measured value stays, and the network is not further from the real one than plain enlarging."""
    real = training_ai._picture(project.photos(), project.pictures[0].name)[..., 1].astype(np.float32) / 255  # green, 2 cm
    small, off = cv2.resize(real, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA), {}
    for method in ("bicubic", "localsr"):
        if method == "localsr" and not there(method):
            continue
        with Enlarger(method, 2) as enlarger:
            large = enlarger.values(small, *np.percentile(small, (0.5, 99.5)))
        assert abs(cv2.resize(large, small.shape[::-1], interpolation=cv2.INTER_AREA) - small).max() < 1e-4
        off[method] = float(abs(large - real).mean())
    print("  a band, twice as large:", ", ".join(f"{method} off by {v:.4f}" for method, v in off.items()))
    assert off.get("localsr", 0) < 1.1 * off["bicubic"]


def test_outline(project: Project):
    fits = []
    for picture in project.pictures:
        for weed in weeds_in(picture):
            middle = Polygon(weed.points).representative_point()
            found = training_ai.outline(project, picture.name, [(middle.x, middle.y, 1)])
            assert found["by"] == "sam"
            fits.append(alike(found["outlines"][found["best"]], weed.points))
    print(f"  SAM: a click on each of {len(fits)} weeds, overlap with the real outline {np.mean(fits):.2f}")
    assert np.mean(fits) > 0.75 and min(fits) > 0.5


def test_beside_a_flight(project: Project):
    """While a flight's map is made, nothing of this is on the card: the processor does it, with the same result."""
    torch = gpu.cuda_torch()
    picture = next(p for p in project.pictures if weeds_in(p))
    weed = weeds_in(picture)[0]
    middle = Polygon(weed.points).representative_point()
    photos = project.photos()

    def click() -> list:
        found = training_ai.outline(project, picture.name, [(middle.x, middle.y, 1)])
        assert found["by"] == "sam"
        return found["outlines"][found["best"]]

    def larger() -> np.ndarray:
        data = training_enhance.compare(photos, picture.name, "localsr", 2, 0, 0, 128)
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR).astype(float)

    before, clear = click(), larger() if there("localsr") else None
    look = training_ai.Similar(project) if there("yoloe") and any(f.shapes for f in project.all_labels().values()) else None
    seen = look and look(picture.name, 0.35)
    real, training_jobs.flight_on_gpu = training_jobs.flight_on_gpu, lambda: "the field map of flight A needs the graphics card"
    try:
        training_ai.free()
        began = time.monotonic()
        beside = click()
        took = time.monotonic() - began
        assert training_ai._loaded["sam"][0] == "cpu" and alike(before, beside) > 0.95
        if clear is not None:
            assert abs(larger() - clear).mean() < 1
        if look:  # what it learned on the card is used on the processor
            assert len(look(picture.name, 0.35)) == len(seen)
        assert torch.cuda.memory_allocated() < 20 * 1024**2, torch.cuda.memory_allocated()
    finally:
        training_jobs.flight_on_gpu = real
    assert alike(before, click()) > 0.95 and training_ai._loaded["sam"][0] == "cuda"
    print(f"  beside a flight's map: the same outline from the processor, in {took:.1f} s with loading SAM")


def measure(project: Project, names: list[str]) -> tuple[float, float]:
    """Of what was found in these pictures: the share that is right, and the share of the weeds that it is."""
    right = found = weeds = 0
    labels = project.all_labels()
    for picture in project.pictures:
        if picture.name in names:
            real, seen = weeds_in(picture), labels[picture.name].shapes
            weeds, found = weeds + len(real), found + len(seen)
            right += sum(any(alike(s.points, w.points) > 0.4 for s in seen) for w in real)
    return right / max(found, 1), right / weeds


def test_found(project: Project):
    """Three pictures are labelled by hand: the AI finds the weeds in the others, not the crop."""
    with_weeds = [p for p in project.pictures if weeds_in(p)]
    for p in with_weeds[:3]:
        project.save(p.name, weeds_in(p), True)
    others = [p.name for p in project.pictures if p not in with_weeds[:3]]
    if gpu.cuda_torch() is not None and there("sam"):
        test_beside_a_flight(project)
    result = training_ai.label_all(project, "similar", 0.35)
    right, share = measure(project, others)
    print(f"  YOLOE: {result['found']} found in {len(others)} pictures, {right:.0%} of them right, {share:.0%} of the weeds")
    assert right > 0.6 and share > 0.6
    project.drop_ai()


def test_typed(project: Project):
    """Somebody types what to look for. How much is found depends on the photos, and these are only drawn: no more is asked
    than marks that lie in the picture, and some on weeds."""
    pictures = [p for p in project.pictures if weeds_in(p)][:2]
    for ai, needs in training_typed.NEEDS.items():
        if not there(*needs):
            continue
        began, hits, marks = time.monotonic(), 0, 0
        look = training_ai.finder(project, "typed", None, training_typed.Wish("find the weeds with large dark green leaves", ai))
        for p in pictures:
            found = training_ai.find(project, p.name, look, 0.05)
            assert all(s.label == "weed" and s.ai and 0 <= v <= SIDE for s in found for point in s.points for v in point)
            marks += len(found)
            hits += sum(any(alike(s.points, w.points) > 0.3 for s in found) for w in weeds_in(p))
        weeds = sum(len(weeds_in(p)) for p in pictures)
        print(f"  {ai}: typed, {marks} marks in {len(pictures)} pictures, on {hits} of {weeds} weeds, {time.monotonic() - began:.0f} s")
        assert hits
    training_typed.unload()
    training_ai.free()


def test_learned(project: Project):
    """A model trained on two thirds of the field finds weeds in the rest."""
    learn = project.pictures[: len(project.pictures) * 2 // 3]
    for p in learn:
        project.save(p.name, weeds_in(p), True)
    photos = {"layer": "RGB", "method": None, "scale": 1}
    name = training_learn.check("small test", [project], photos, 30)
    began = time.monotonic()
    about = training_learn.learn(name, [project], photos, 30)
    others = [p.name for p in project.pictures if p not in learn]
    result = training_ai.label_all(project, "model", about["confidence"], name)
    right, share = measure(project, others)
    print(f"  YOLO: trained {about['rounds']} rounds in {time.monotonic() - began:.0f} s, then {result['found']} found in "
          f"{len(others)} pictures, {right:.0%} of them right, {share:.0%} of the weeds")
    assert right > 0.5 and share > 0.5


def main():
    for model in training_models.CATALOGUE.values():
        if (FILES / model.file).is_file():
            shutil.copyfile(FILES / model.file, training_models.folder() / model.file)
    if os.environ.get("AGROTWIN_TEST_OLLAMA"):
        ollama.USUAL = (os.environ["AGROTWIN_TEST_OLLAMA"],)
    project = cut(orthophoto("North", nir=False))
    test_enlarged(project)
    test_values(project)
    if there("sam"):
        test_outline(project)
    if there("yoloe"):
        test_found(project)
    test_typed(project)
    if there("yolo") and gpu.cuda_torch() is not None:
        test_learned(project)
    training_ai.free()
    missing = ", ".join(left_out)
    print("training networks: all checks passed" + (f" (not on this computer: {missing})" if missing else ""))


if __name__ == "__main__":
    main()
