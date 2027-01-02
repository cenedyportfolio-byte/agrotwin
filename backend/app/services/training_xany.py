"""Opens the images and labels of Training OP in X-AnyLabeling, a program of
its own (https://github.com/CVHub520/X-AnyLabeling, GPL-3.0), which has more
tools for labelling than the page "Annotate". Both work on the same JSON files,
so nothing is copied: what is changed there is on the page afterwards
(training_labels.Project.catch_up writes YOLO's and COCO's files anew).

It opens on the screen of the computer AgroTwin runs on. Used is the one that
was downloaded on the page "AI models" (training_models), else one that somebody
installed on this computer.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from app.services import training_models
from app.services.training_labels import CLASSES, JSON, Project
from app.services.training_service import IMAGES, RGB, TrainingProblem

log = logging.getLogger(__name__)

NAME = "X-AnyLabeling"
MISSING = f"{NAME} is not on this computer yet. Download it on the page “AI models”."
NO_SCREEN = f"{NAME} needs a screen, and AgroTwin runs on a computer without one."
STARTS_WITHIN_S = 4.0  # most of what is wrong shows by then; the page asks for a later end (`ended`)
INSTALLS_WITHIN_S = 600
# What AgroTwin's own programs need, and this one must not get: other versions of the same libraries
NOT_FOR_IT = ("LD_", "PYTHON", "QT_", "NVBLAS", "AGROTWIN_", "VIRTUAL_ENV")
ITS_CPP = 30  # the program for Linux brings along libstdc++.so.6.0.30
CLOSED = (0, -1, -2, -9, -15)  # how it ends when somebody closes it, or the computer is shut down

_open: dict[Path, subprocess.Popen] = {}
_lock = threading.Lock()


def problem() -> str | None:
    """Why it can't be opened; None: it can."""
    if sys.platform == "linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return NO_SCREEN
    return None if training_models.ready(training_models.XANY) or _installed() else MISSING


def _installed() -> Path | None:
    """One that somebody installed, or AgroTwin did on Windows."""
    found = shutil.which("xanylabeling")
    if found:
        return Path(found)
    if sys.platform != "win32":
        return None
    places = [Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs" / NAME]
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{NAME}_is1") as key:
                places.insert(0, Path(winreg.QueryValueEx(key, "InstallLocation")[0]))
        except OSError:
            continue
    return next((there for place in places if (there := place / f"{NAME}.exe").is_file()), None)


def _program() -> list[str]:
    """What is started, with what belongs to it alone."""
    if sys.platform == "win32":  # what was downloaded there installs it
        found = _installed()
        if found is None:
            setup = training_models.need(training_models.XANY)
            log.info("training: installing %s", NAME)
            try:
                subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=INSTALLS_WITHIN_S)
            except (OSError, subprocess.SubprocessError) as exc:
                raise TrainingProblem(f"{NAME} could not be installed ({exc}). Start this file by hand: {setup}") from exc
            found = _installed()
            if found is None:
                raise TrainingProblem(f"{NAME} could not be installed. Start this file by hand: {setup}")
        return [str(found)]
    if not training_models.ready(training_models.XANY):
        found = _installed()
        if found is None:
            raise TrainingProblem(MISSING)
        return [str(found)]
    path = training_models.need(training_models.XANY)
    path.chmod(0o755)
    own = training_models.folder() / "xanylabeling"  # its settings, and the models it fetches when somebody uses them there
    own.mkdir(exist_ok=True)
    newer = _newer_cpp()
    return [*(["env", f"LD_PRELOAD={newer}"] if newer else []), str(path), "--work-dir", str(own)]


def _newer_cpp() -> Path | None:
    """This system's C++ library, when it is newer than the one the program
    brings along. Then the system's graphics driver needs the newer one, and
    without it the program ends with "Could not initialize GLX"."""
    for folder in ("/usr/lib/x86_64-linux-gnu", "/usr/lib64", "/usr/lib"):
        path = Path(folder, "libstdc++.so.6")
        if path.exists():
            number = path.resolve().name.rsplit(".", 1)[-1]  # libstdc++.so.6.0.33
            return path if number.isdigit() and int(number) > ITS_CPP else None
    return None


def _begin(command: list[str], said: Path) -> subprocess.Popen:
    """Starts it, with what it says in the file `said`. It stays open when
    AgroTwin is ended; only on Windows run.ps1 ends with AgroTwin all it has
    started. Nothing is lost then: the program saves by itself."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(NOT_FOR_IT)}
    here = training_models.folder()  # a folder nobody deletes meanwhile
    if sys.platform == "win32":
        # As from the Start menu, without a place for its messages. In a file they would be written in
        # Windows' own set of letters, which lacks some that it uses, and it would stop at the first one.
        said.unlink(missing_ok=True)
        return subprocess.Popen(command, cwd=here, env=env,
                                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    with said.open("wb") as out:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, cwd=here, env=env,
                                start_new_session=True)


def _log_file() -> Path:
    return training_models.folder() / "xanylabeling.log"


def ended(project: Project) -> str | None:
    """What went wrong, when the one that was opened for these images ended by itself."""
    now = _open.get(project.folder)
    if now is None or now.poll() in (None, *CLOSED):
        return None
    said = _log_file()
    if not said.exists():
        return f"{NAME} ended by itself. Try to start it from the Start menu: it says there what is wrong."
    last = said.read_text(encoding="utf-8", errors="replace").strip().split("\n")[-1][:300]
    return f"{NAME} ended by itself{f': {last}' if last else ''}. More is in {said}."


def start(project: Project) -> None:
    """Opens the group's images with their labels; a TrainingProblem when that can't be."""
    why = problem()
    if why:
        raise TrainingProblem(why)
    shown = next((s for s in project.shown() if s["scale"] == 1), None)
    if shown is None or shown["layer"] not in RGB and shown["format"] == "tif":
        raise TrainingProblem("There are no images it can show: cut the orthophoto into JPG or PNG images first.")
    with _lock:
        if (running := _open.get(project.folder)) and running.poll() is None:
            raise TrainingProblem(f"{NAME} shows these images already. Look for its window.")
        project.begin()
        command = [*_program(), "--filename", str(project.set_folder(shown["name"]) / IMAGES), "--output", str(project.folder / JSON),
                   "--labels", str(project.folder / CLASSES), "--nodata", "--autosave", "--no-auto-update-check"]
        try:
            now = _open[project.folder] = _begin(command, _log_file())
        except OSError as exc:
            raise TrainingProblem(f"{NAME} could not be started ({exc}).") from exc
    end = time.monotonic() + STARTS_WITHIN_S
    while time.monotonic() < end and now.poll() is None:
        time.sleep(0.05)
    if why := ended(project):
        raise TrainingProblem(why)
    log.info("training: %s opened for %s", NAME, project.group)
