"""The AI models Training OP works with - enhancing, labelling, finding what
somebody types, training - and the program X-AnyLabeling.

AgroTwin works without them, and loads none by itself: a file comes from the
internet only when an admin presses Download on the page "AI models". It is
fetched from where its makers publish it, in the version named here, and used
only when its SHA-256 is the expected one (a .pt file can carry program code).
For a computer without internet, the file can be copied into the folder by hand.

Two kinds are different:
- a model that runs in Ollama (needs "ollama") is fetched and kept by Ollama;
- SAM 3 is given by Meta to everybody in person: `steps` say how to get it, and
  training_sam3 looks whether the file is the right one.

    data/models/training/
        sam2.1_s.pt, ...              the files of CATALOGUE
        <name>/model.json, best.pt    a model trained here (training_learn)

Detectors that run in the analysis of every flight are something else:
data/models/<name>/manifest.json (detector_service).
"""

from __future__ import annotations

import hashlib
import logging
import platform
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from importlib import metadata, util
from pathlib import Path

from app.config import settings
from app.services import ollama
from app.services.storage_service import move
from app.services.training_service import MIN_FREE_BYTES, TrainingProblem

log = logging.getLogger(__name__)

ULTRALYTICS = (8, 4)  # the oldest version that knows YOLO26 and YOLOE-26
TRIES = 4  # a broken connection is taken up again where it stopped
PAUSE_S = 2.0  # before the second try; then twice as long each time
PIECE_BYTES = 1 << 18
SETUP_AGAIN = "Run AgroTwin's setup once more on this computer, then start it again."


SAM3_PAGE = "https://huggingface.co/facebook/sam3"


@dataclass(frozen=True)
class ModelFile:
    id: str
    name: str
    use: str  # enhance | label | words | train | program
    about: str
    file: str  # its name in the folder, or in Ollama
    url: str  # where it comes from; for a person who must get it: the page to begin with
    size: int
    sha256: str  # "": its makers don't say it
    licence: str
    credit: str
    needs: str  # what it runs with: torch | ultralytics | ollama | screen
    steps: tuple[str, ...] = ()  # what a person does to get it, where AgroTwin can't

    def complete(self, size: int) -> bool:
        """A file with so many bytes can be all of it."""
        return size == self.size if self.sha256 else size > self.size // 2


def _x_anylabeling() -> ModelFile:
    """The program for this kind of computer."""
    base = "https://github.com/CVHub520/X-AnyLabeling/releases/download/v4.3.5/"
    usual = platform.machine().lower() in ("x86_64", "amd64")
    file, size, sha256 = {
        "linux": ("X-AnyLabeling-v4.3.5-Linux-CPU", 450_908_472,
                  "fe0123a4f1c7ec48f5c2b7f71785ba52dbe9ab60885379df7b2ce1d9c03c002e"),
        "win32": ("X-AnyLabeling-v4.3.5-Windows-CPU-Setup.exe", 358_203_616,
                  "f073a5c1e10ca8b05fc6d684b1ee15d1f8369114083c34a98496609f839c12f3"),
    }.get(sys.platform if usual else "", ("X-AnyLabeling", 0, ""))
    return ModelFile(
        XANY, "X-AnyLabeling", "program",
        "A separate program for labelling, with more tools than the page “Annotate”. The page opens your images and labels in it, "
        "and takes over what you change there.",
        file, base + file if size else "https://github.com/CVHub520/X-AnyLabeling", size, sha256,
        "GPL-3.0", "X-AnyLabeling by Wei Wang (https://github.com/CVHub520/X-AnyLabeling)", "screen",
        () if size else ("Get X-AnyLabeling 4 for this computer from its page, and install it as it says there.",
                         "AgroTwin finds it when it can be started by typing “xanylabeling” in a terminal."))


XANY = "xanylabeling"


CATALOGUE = {m.id: m for m in (
    ModelFile(
        "localsr", "LocalSR Photo", "enhance",
        "Makes the images 2 or 4 times larger and clearer, and stays close to the original. Fast.",
        "4xLocalSRPhoto_PULSE-96x12.safetensors",
        "https://github.com/HerRei/localsr-models/releases/download/v1/4xLocalSRPhoto_PULSE-96x12.safetensors",
        8_142_848, "5446207377284658a3c306dd5eac0aa2662f4f9344ee10f59ea3ab4ec67c18c1",
        "CC BY 4.0", "LocalSR models by Hermes Reisner (https://github.com/HerRei/localsr-models), CC BY 4.0", "torch"),
    ModelFile(
        "realesrgan", "Real-ESRGAN x4plus", "enhance",
        "Sharper to look at, but it paints details that are not in the photo. About 12 times slower.",
        "RealESRGAN_x4plus.pth",
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
        67_040_989, "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1",
        "BSD 3-Clause", "Real-ESRGAN by Xintao Wang and others (https://github.com/xinntao/Real-ESRGAN)", "torch"),
    ModelFile(
        "sam", "SAM 2.1", "label",
        "Click on a plant and it draws the outline. It also cleans up the outlines of the other models.",
        "sam2.1_s.pt", "https://github.com/ultralytics/assets/releases/download/v8.4.0/sam2.1_s.pt",
        92_319_866, "60f9e43f1307be192eef341437e02c40f32cd61cf36a97a203a0998a2952873a",
        "Apache 2.0", "Segment Anything Model 2.1 by Meta (https://github.com/facebookresearch/sam2)", "ultralytics"),
    ModelFile(
        "yoloe", "YOLOE-26", "label",
        "Finds what looks like the weeds you have outlined, in this image or in all images.",
        "yoloe-26l-seg.pt", "https://github.com/ultralytics/assets/releases/download/v8.4.0/yoloe-26l-seg.pt",
        79_417_413, "a612d2d505f24e14d87ec82d688b823b6cb600646664f16125ce6c84ce360da9",
        "AGPL-3.0", "YOLOE by Tsinghua University and Ultralytics (https://github.com/ultralytics/ultralytics)",
        "ultralytics"),
    ModelFile(
        "sam3", "SAM 3", "words",
        "Made for exactly this: you type what to look for, and it outlines all it finds. English words. Needs a graphics card "
        "with 6 GB or more to be fast. Meta gives the file to everybody in person, so you have to ask for it.",
        "sam3.pt", SAM3_PAGE, 3_450_062_241, "",
        "SAM License (Meta)", "Segment Anything Model 3 by Meta (https://github.com/facebookresearch/sam3)", "ultralytics",
        ("Make a free account on huggingface.co, and open the page of SAM 3 there.",
         "Fill in the form on that page and accept Meta's licence. Then wait until they have said yes.",
         "On the same page open “Files and versions” and download sam3.pt.",
         "Put the file into the folder named here.")),
    ModelFile(
        "vlm", "Qwen3-VL 4B", "words",
        "An AI that reads and sees (VLM). It understands whole sentences, such as “find the weeds, not the soybeans”. English works "
        "best. Slow. For a graphics card with 6 GB or more.",
        "qwen3-vl:4b-instruct", "https://ollama.com/library/qwen3-vl", 3_337_225_651, "",
        "Apache 2.0", "Qwen3-VL by the Qwen team of Alibaba Cloud (https://github.com/QwenLM/Qwen3-VL)", "ollama"),
    ModelFile(
        "vlm_large", "Qwen3-VL 8B", "words",
        "The larger one of the two: it sees more, and is slower. For a graphics card with 12 GB or more.",
        "qwen3-vl:8b-instruct", "https://ollama.com/library/qwen3-vl", 6_190_971_795, "",
        "Apache 2.0", "Qwen3-VL by the Qwen team of Alibaba Cloud (https://github.com/QwenLM/Qwen3-VL)", "ollama"),
    ModelFile(
        "words", "Words for YOLOE-26", "words",
        "With this, YOLOE-26 also finds what you type. Simple English words such as “weed”. Fast. It needs YOLOE-26 too.",
        "mobileclip2_b.ts", "https://github.com/ultralytics/assets/releases/download/v8.4.0/mobileclip2_b.ts",
        253_794_476, "35d7f213e4d75f38514e4656ad3cb91158bd33e3805d8ac349f23b186f66982f",
        "Apple ML Research (for research only)", "MobileCLIP2 by Apple (https://github.com/apple/ml-mobileclip)", "ultralytics"),
    ModelFile(
        "yolo", "YOLO26 nano", "train",
        "The starting point of your own weed detector: it is trained further with your labels.",
        "yolo26n-seg.pt", "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo26n-seg.pt",
        6_719_965, "361fbfabab285c3237700b6bb91d7ecfa602cd945fffda8dbe1242829b71e73f",
        "AGPL-3.0", "YOLO26 by Ultralytics (https://github.com/ultralytics/ultralytics)", "ultralytics"),
    _x_anylabeling(),
)}


IN_OLLAMA = {m.file for m in CATALOGUE.values() if m.needs == "ollama"}


@dataclass
class _Download:
    received: int = 0
    error: str | None = None
    running: bool = True
    stop: threading.Event = field(default_factory=threading.Event)


_downloads: dict[str, _Download] = {}
_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="agrotwin-models")
_right: dict[str, tuple[int, int]] = {}  # files whose SHA-256 was right: their size and time then
_wrong: dict[str, tuple[int, int]] = {}


def folder() -> Path:
    here = settings.models_dir / "training"
    here.mkdir(parents=True, exist_ok=True)
    return here


# ---------------------------------------------------------------------------
# what is there
# ---------------------------------------------------------------------------


def package_problem(needs: str) -> str | None:
    """Why what runs with this can't be used here; None: it can."""
    if needs == "ollama":
        return None if ollama.servers() else (
            "This needs Ollama, a free program that runs AI models on this computer. It is not there, or not started.")
    if needs == "screen":
        return None
    if util.find_spec("torch") is None:
        return ("This needs PyTorch, which AgroTwin's setup installs on a computer with an NVIDIA graphics card. "
                "It is not on this computer.")
    if needs == "ultralytics":
        try:
            version = metadata.version("ultralytics")
        except metadata.PackageNotFoundError:
            return f"This needs the Ultralytics package. {SETUP_AGAIN}"
        if tuple(int(n) for n in version.split(".")[:2]) < ULTRALYTICS:
            return f"The Ultralytics package on this computer is too old ({version}). {SETUP_AGAIN}"
    return None


def listing() -> list[dict]:
    """Every model of the catalogue, and how things stand with it."""
    out = []
    for model in CATALOGUE.values():
        download, problem = _downloads.get(model.id), package_problem(model.needs)
        loading = download is not None and download.running
        state = "downloading" if loading else _state(model)
        out.append({
            "id": model.id, "name": model.name, "use": model.use, "about": model.about, "file": model.file,
            "url": model.url, "size_bytes": model.size, "licence": model.licence, "credit": model.credit,
            "state": state, "received_bytes": download.received if loading else 0,
            "error": download.error if download and not loading and state != "ready" else None,
            "problem": problem, "get": ollama.PAGE if problem and model.needs == "ollama" else None,
            "steps": list(model.steps), "folder": str(folder()) if model.steps and model.size else None})
    return out


def _state(model: ModelFile) -> str:
    """missing | ready | damaged"""
    if model.needs == "ollama":
        return "ready" if ollama.server_of(model.file) else "missing"
    stamp = _stamp(folder() / model.file)
    if stamp is None or not stamp[0]:
        return "missing"
    return "ready" if model.complete(stamp[0]) and _wrong.get(model.id) != stamp else "damaged"


def ready(model_id: str) -> bool:
    """It is there and can be used: `need` will most likely not refuse it."""
    model = CATALOGUE[model_id]
    return _state(model) == "ready" and package_problem(model.needs) is None


def need(model_id: str) -> Path | None:
    """The model's file, checked; a TrainingProblem when it can't be used. None:
    Ollama keeps it."""
    model = CATALOGUE[model_id]
    problem = package_problem(model.needs)
    if problem:
        raise TrainingProblem(f"{problem} You get it from {ollama.PAGE}." if model.needs == "ollama" else problem)
    if _state(model) == "missing":
        raise TrainingProblem(f"{model.name} is not on this computer yet. " + (
            "The page “AI models” says how you get it." if model.steps else "Download it on the page “AI models”."))
    if model.needs == "ollama":
        return None
    path = folder() / model.file
    stamp = _stamp(path)
    if model.sha256 and _right.get(model_id) != stamp:
        if stamp[0] != model.size or _sha256(path) != model.sha256:
            _wrong[model_id] = stamp
            raise TrainingProblem(f"The file of {model.name} is damaged, or another version. Delete it on the page "
                                  "“AI models” and download it again.")
        _right[model_id] = stamp
    return path


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def delete(model_id: str) -> None:
    cancel(model_id)
    model = CATALOGUE[model_id]
    if model.needs == "ollama":
        try:
            ollama.delete(model.file)
        except ollama.OllamaProblem as exc:
            raise TrainingProblem(f"Ollama could not delete it: {exc}.") from exc
    else:
        for path in (folder() / model.file, _part(model)):
            path.unlink(missing_ok=True)
    _downloads.pop(model_id, None)


# ---------------------------------------------------------------------------
# fetching one
# ---------------------------------------------------------------------------


def _part(model: ModelFile) -> Path:
    return folder() / f"{model.file}.part"


def download(model_id: str) -> None:
    """Starts fetching the file, unless that is under way."""
    model = CATALOGUE[model_id]
    if model.steps:
        raise TrainingProblem(f"AgroTwin can't download {model.name} for you. The page “AI models” says how you get it.")
    with _lock:
        if model_id in _downloads and _downloads[model_id].running:
            return
        now = _downloads[model_id] = _Download()
    _pool.submit(_pull if model.needs == "ollama" else _fetch, model, now)


def cancel(model_id: str) -> None:
    """Stops fetching it. What has arrived stays, for the next time."""
    if model_id in _downloads:
        _downloads[model_id].stop.set()


def _fetch(model: ModelFile, now: _Download) -> None:
    part = _part(model)
    try:
        if shutil.disk_usage(folder()).free < model.size + MIN_FREE_BYTES:
            raise TrainingProblem("There is not enough room on AgroTwin's disk.")
        for attempt in range(1, TRIES + 1):
            try:
                _receive(model, part, now)
                break
            except (OSError, urllib.error.URLError) as exc:  # no connection, or it broke off
                refused = isinstance(exc, urllib.error.HTTPError) and exc.code < 500
                log.warning("models: %s, try %d: %s", model.file, attempt, exc)
                if attempt == TRIES or refused:
                    raise TrainingProblem(
                        f"The file could not be downloaded ({getattr(exc, 'reason', None) or exc}). Is this computer "
                        "connected to the internet? Press Download again: it carries on where it stopped.") from exc
                now.stop.wait(PAUSE_S * 2 ** (attempt - 1))
            if now.stop.is_set():
                return
        if now.stop.is_set():
            return
        if part.stat().st_size != model.size or _sha256(part) != model.sha256:
            part.unlink(missing_ok=True)
            raise TrainingProblem("The file that arrived is not the expected one, so it was deleted. Try again later.")
        move(part, folder() / model.file)
        _right[model.id] = _stamp(folder() / model.file) or (0, 0)
        log.info("models: %s downloaded", model.file)
    except TrainingProblem as exc:
        now.error = str(exc)
    except Exception as exc:
        log.exception("models: %s", model.file)
        now.error = f"The file could not be saved ({exc})."
    finally:
        now.running = False


def _pull(model: ModelFile, now: _Download) -> None:
    """Ollama fetches it, and checks it."""
    def tell(received: int) -> None:
        now.received = received

    try:
        ollama.pull(model.file, tell, now.stop.is_set)
        if not now.stop.is_set():
            log.info("models: Ollama has %s now", model.file)
    except ollama.OllamaProblem as exc:
        log.warning("models: %s: %s", model.file, exc)
        now.error = f"Ollama could not download it: {exc}. Press Download again: it carries on where it stopped."
    except Exception as exc:
        log.exception("models: %s", model.file)
        now.error = f"Ollama could not download it ({exc})."
    finally:
        now.running = False


def _receive(model: ModelFile, part: Path, now: _Download) -> None:
    """Adds to `part` what is still missing of the file."""
    have = part.stat().st_size if part.exists() else 0
    if have > model.size:
        part.unlink()
        have = 0
    now.received = have
    if have == model.size:
        return
    request = urllib.request.Request(model.url, headers={"Range": f"bytes={have}-"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        if answer.status != 206:  # the whole file, from its beginning
            now.received = 0
        with part.open("ab" if now.received else "wb") as out:
            while not now.stop.is_set() and (piece := answer.read1(PIECE_BYTES)):
                out.write(piece)
                now.received += len(piece)
                if now.received > model.size:
                    break  # not the file we know: the check that follows refuses it
    if now.received < model.size and not now.stop.is_set():
        raise OSError("the connection broke off")


def wait(model_id: str, seconds: float = 600) -> None:
    """Until its download has ended (for tests)."""
    end = time.monotonic() + seconds
    while _downloads[model_id].running and time.monotonic() < end:
        time.sleep(0.05)
