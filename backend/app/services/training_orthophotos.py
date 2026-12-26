"""Orthophotos added from somebody's disk for Training OP: made elsewhere, or of
a flight that is not in AgroTwin.

    data/training/<name>/
        <name>.tif                 the copy that was added; the file on the disk stays as it is
        <name>_RGB/, <name>_TIF/   the pictures cut from it (training_service)

A file arrives in pieces (begin, add_piece, finish): an orthophoto is often
larger than what a web request may carry, and after a broken connection the
upload carries on where it stopped. A folder with one .tif in it that somebody
puts into data/training/ by hand works the same.

The cutting runs on a thread of its own, one at a time. These orthophotos are
no flights, so their jobs are not in the database: they are kept in memory, in
the form of a flight's job, and a restart of the server forgets them.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import BinaryIO

from app import models
from app.config import settings
from app.services import processing_service, progress, results_service, training_service
from app.services.training_service import MIN_FREE_BYTES, Options, Source, TrainingProblem

log = logging.getLogger(__name__)

SUFFIXES = (".tif", ".tiff")
UPLOADS = ".uploads"
UPLOAD_KEPT_S = 24 * 3600  # an upload nobody finished
MAP = ("added", "")  # the one map of these sources, as Options.kind and layer


# ---------------------------------------------------------------------------
# adding a file
# ---------------------------------------------------------------------------


def _uploads() -> Path:
    here = settings.training_dir / UPLOADS
    here.mkdir(parents=True, exist_ok=True)
    return here


def _upload(upload_id: str) -> tuple[Path, dict]:
    """The file so far, and what was said about it."""
    path = _uploads() / f"{upload_id}.tif"
    if not re.fullmatch(r"[0-9a-f]{32}", upload_id) or not path.is_file():
        raise LookupError("This upload is not known any more. Add the file again.")
    return path, json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))


def begin(filename: str, size: int) -> str:
    """Makes room for a file of `size` bytes and returns the upload's id."""
    name = PureWindowsPath(filename).name  # also cuts a path with "/"
    if Path(name).suffix.lower() not in SUFFIXES:
        raise TrainingProblem("Choose an orthophoto saved as TIFF (.tif or .tiff).")
    here = _uploads()
    for old in here.iterdir():
        if time.time() - old.stat().st_mtime > UPLOAD_KEPT_S:
            old.unlink(missing_ok=True)
    free = shutil.disk_usage(here).free
    if free - size < MIN_FREE_BYTES:
        raise TrainingProblem(f"There is not enough room for this file on AgroTwin's disk: it has "
                              f"{free / 1024**3:.1f} GB free, and the file is {size / 1024**3:.1f} GB.")
    upload_id = uuid.uuid4().hex
    path = here / f"{upload_id}.tif"
    path.with_suffix(".json").write_text(json.dumps({"name": Path(name).stem, "size": size}), encoding="utf-8")
    path.touch()
    return upload_id


def add_piece(upload_id: str, offset: int, piece: BinaryIO) -> int:
    """Adds a piece that starts at `offset`, and returns how many bytes are
    there now. A piece that does not start where the file ends (it came twice)
    is not added: the answer says where to carry on."""
    path, about = _upload(upload_id)
    have = path.stat().st_size
    if offset != have:
        return have
    try:
        with path.open("ab") as out:
            shutil.copyfileobj(piece, out, 1 << 20)
    except OSError as exc:  # a full disk: back to the last whole piece
        with path.open("r+b") as out:
            out.truncate(have)
        raise TrainingProblem("The file could not be saved: is AgroTwin's disk full?") from exc
    now = path.stat().st_size
    if now > about["size"]:
        cancel(upload_id)
        raise TrainingProblem("More arrived than the file holds. Was it changed meanwhile? Add it again.")
    return now


def finish(upload_id: str) -> str:
    """Checks the complete file and gives it its folder; returns the folder's
    name. A file that can't be used is deleted again."""
    path, about = _upload(upload_id)
    if path.stat().st_size != about["size"]:
        raise TrainingProblem("The file has not arrived completely. Add it again.")
    try:
        _check_file(path)
    except TrainingProblem:
        cancel(upload_id)
        raise
    wanted = results_service.name_part(about["name"], 80) or "orthophoto"
    name, n = wanted, 1
    while True:
        folder = settings.training_dir / name
        try:
            folder.mkdir()
            break
        except FileExistsError:
            n += 1
            name = f"{wanted}_{n}"
    os.replace(path, folder / f"{name}.tif")
    cancel(upload_id)  # what was said about it
    log.info("training: orthophoto %s added", name)
    return name


def _check_file(path: Path) -> None:
    import rasterio
    from rasterio.enums import ColorInterp
    from rasterio.errors import RasterioError

    try:
        # only as what it says it is: other formats can point at other files
        with rasterio.open(path, driver="GTiff") as src:
            palette = src.colorinterp[0] == ColorInterp.palette
            src.read(1, window=((src.height - 1, src.height), (src.width - 1, src.width)))  # its end is there too
    except RasterioError as exc:
        raise TrainingProblem("This file can't be read as a TIFF picture. Is it complete?") from exc
    if palette:
        raise TrainingProblem("This TIFF stores its colours in a colour table. Save it as RGB and add it again.")


def cancel(upload_id: str) -> None:
    if re.fullmatch(r"[0-9a-f]{32}", upload_id):
        for suffix in (".tif", ".json"):
            (_uploads() / f"{upload_id}{suffix}").unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# the orthophotos on disk
# ---------------------------------------------------------------------------


def _file(folder: Path) -> Path | None:
    if folder.name.startswith(".") or not folder.is_dir():
        return None
    return next((p for p in sorted(folder.iterdir()) if p.suffix.lower() in SUFFIXES and p.is_file()), None)


def listing() -> list[dict]:
    """The added orthophotos, the newest first."""
    out = []
    for folder in settings.training_dir.iterdir():
        if path := _file(folder):
            stat = path.stat()
            out.append({"id": folder.name, "size_bytes": stat.st_size,
                        "added_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc)})
    return sorted(out, key=lambda o: o["added_at"], reverse=True)


def find(name: str) -> Source | None:
    """An added orthophoto; a name is never used as a path."""
    folder = next((p for p in settings.training_dir.iterdir() if p.name == name), None)
    path = _file(folder) if folder else None
    if path is None:
        return None
    return Source(label=results_service.name_part(name, 80) or "orthophoto", root=folder, maps={MAP: path},
                  about={"orthophoto": path.name})


def delete(source: Source) -> int:
    """Deletes the copy and the sets cut from it. Returns how many other files
    (labels, say) were left in its folder."""
    if processing_service.is_running(job(source.root.name)):
        raise TrainingProblem("Images are being cut from this orthophoto. Wait for that to finish.")
    source.maps[MAP].unlink()
    for made in training_service.sets(source.root):
        training_service.delete(source.root / made["name"])
    (source.root / f"{source.maps[MAP].name}.aux.xml").unlink(missing_ok=True)  # GDAL's notes on the file
    _jobs.pop(source.root.name, None)
    try:
        source.root.rmdir()
        return 0
    except OSError:  # something is still in it
        return sum(1 for p in source.root.rglob("*") if p.is_file())


# ---------------------------------------------------------------------------
# cutting them
# ---------------------------------------------------------------------------

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="agrotwin-training")
_jobs: dict[str, models.ProcessingJob] = {}  # the latest of each orthophoto; never added to a database session
_lock = threading.Lock()


class AlreadyRunning(Exception):
    pass


def job(name: str) -> models.ProcessingJob | None:
    return _jobs.get(name)


def start(source: Source, options: Options) -> models.ProcessingJob:
    name, now = source.root.name, processing_service.utcnow()
    (step,) = processing_service.TRAINING_STEPS
    with _lock:
        if processing_service.is_running(_jobs.get(name)):
            raise AlreadyRunning(name)
        new = _jobs[name] = models.ProcessingJob(
            id=uuid.uuid4().hex[:12], survey_id=name, status="QUEUED", current_step=step, created_at=now, queued_at=now,
            steps_json=json.dumps([{"key": step, "label": processing_service.STEP_LABELS[step], "status": "pending"}]))
    _worker.submit(_run, new, source, options)
    return new


def _run(job: models.ProcessingJob, source: Source, options: Options) -> None:
    def step(**changes) -> None:
        job.steps_json = json.dumps([{**json.loads(job.steps_json)[0], **changes}])

    def now() -> str:
        return processing_service.utcnow().isoformat(timespec="seconds")

    step(started_at=now())
    job.started_at, job.status = processing_service.utcnow(), "PROCESSING"
    try:
        with progress.tracking(job.id, job.current_step):
            training_service.run(source, options)
        step(status="complete", done_at=now())
        status = "COMPLETED"
    except Exception as exc:
        expected = isinstance(exc, processing_service.FlightProblem)
        if not expected:
            log.exception("training: %s", job.survey_id)
        job.error_message = str(exc) if expected else "The training images could not be made. The orthophoto was not changed."
        job.error_detail = exc.detail if expected else f"{type(exc).__name__}: {exc}"
        step(status="failed")
        status = "FAILED"
    job.finished_at = processing_service.utcnow()
    job.status = status  # last: whoever sees it finds the rest in place
