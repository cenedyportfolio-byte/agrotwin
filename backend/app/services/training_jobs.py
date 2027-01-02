"""The jobs of Training OP that are not in the database: cutting an orthophoto
from somebody's disk, enhancing, labelling with AI, training a model. They are
kept in memory, in the form of a flight's job (processing_service), so the page
shows them like one. A restart of the server forgets them.

Two lines, one job of each at a time: "cut" and "ai". They can be stopped by the
admin. What needs the GPU lets the map of a flight go first (`report`), and that
map begins when the GPU's memory is given back (`make_room`): how fine it gets
depends on how much is free.

The work calls this without knowing which job it is, as with progress.py;
outside a job - tests, scripts - every call does nothing:

    for i, picture in enumerate(pictures, 1):
        ...
        training_jobs.report(i, len(pictures), "images")
    training_jobs.next_step()
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from app import models
from app.database import SessionLocal
from app.services import gpu, processing_service, progress, queue_service
from app.services.training_service import TrainingProblem

log = logging.getLogger(__name__)

LOOK_EVERY_S = 5.0  # how often a job looks whether a flight's map needs the GPU
ROOM_WITHIN_S = 60.0  # how long such a map waits for the jobs at most
LARGE_GPU = 12 * 1024**3  # bytes: a GPU with this much has room for these jobs beside OpenDroneMap,
FOR_ODM = 6 * 1024**3  # when so much stays free for it: it makes detailed maps on a GPU of this size
ODM_STEPS = ("odm_prepare", "odm_reconstruction", "odm_import")  # of a detailed map: AgroTwin's own GPU work comes after them


class AlreadyRunning(Exception):
    pass


class Stopped(Exception):
    """The admin stopped the job."""


@dataclass
class Job:
    kind: str  # cut | enhance | label | learn
    key: str  # what it works on, such as an orthophoto: one job of each kind at a time
    record: models.ProcessingJob  # never added to a database session
    uses: tuple[Path, ...] = ()  # folders that must stay as they are while it runs
    needs_gpu: bool = False
    stop: threading.Event = field(default_factory=threading.Event)
    gave_back: threading.Event = field(default_factory=threading.Event)  # it waits, and has nothing on the GPU
    result: dict = field(default_factory=dict)  # what came of it, for the page

    @property
    def running(self) -> bool:
        return processing_service.is_running(self.record)

    def to_dict(self) -> dict:
        return {**processing_service.job_to_dict(self.record), "kind": self.kind, "result": self.result}


_jobs: dict[tuple[str, str], Job] = {}  # the latest of each kind and key
_lock = threading.Lock()
_lines = {name: ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"agrotwin-training-{name}") for name in ("cut", "ai")}
_local = threading.local()
give_back: list[Callable[[], None]] = []  # asked for the GPU's memory when a flight's map or the next job needs it


def latest(kind: str, key: str) -> Job | None:
    return _jobs.get((kind, key))


def start(kind: str, key: str, steps: list[str], work: Callable[[], dict | None], failure: str,
          uses: Iterable[Path] = (), needs_gpu: bool = False) -> Job:
    """Puts `work` in line; AlreadyRunning when this kind of job is under way
    for `key`. What it returns is the job's `result`. `failure`: what is said
    when it ends with an error nobody expected."""
    now = processing_service.utcnow()
    with _lock:
        before = _jobs.get((kind, key))
        if before is not None and before.running:
            raise AlreadyRunning(key)
        job = _jobs[kind, key] = Job(kind, key, models.ProcessingJob(
            id=uuid.uuid4().hex[:12], survey_id=key, status="QUEUED", current_step=steps[0], created_at=now, queued_at=now,
            steps_json=json.dumps([{"key": s, "label": processing_service.STEP_LABELS[s], "status": "pending"} for s in steps]),
        ), tuple(uses), needs_gpu)
    _lines["cut" if kind == "cut" else "ai"].submit(_run, job, work, failure)
    return job


def stop(job_id: str) -> bool:
    """Ends the job with this id as soon as it can be. False: it is not running."""
    job = next((j for j in _jobs.values() if j.record.id == job_id and j.running), None)
    if job is None:
        return False
    job.stop.set()
    if job.record.status == "QUEUED":
        _forget(job)
    return True


def stop_all() -> None:
    """The server is shutting down."""
    for job in list(_jobs.values()):
        job.stop.set()


def forget(kind: str, key: str) -> None:
    """What it worked on is gone."""
    _jobs.pop((kind, key), None)


def check_unused(*folders: Path) -> None:
    """A TrainingProblem when a running job works with one of these folders."""
    for job in list(_jobs.values()):
        if job.running and any(used == folder or folder in used.parents for used in job.uses for folder in folders):
            raise TrainingProblem("A running job is using these images. Wait for it to finish, or stop it first.")


# ---------------------------------------------------------------------------
# from inside a job
# ---------------------------------------------------------------------------


def report(done: float, total: float, unit: str = "", said: str | None = None, wait: bool = True) -> None:
    """`done` of `total` are finished; `said` instead of "3 of 10 images". Raises
    Stopped when the admin stopped the job; waits while a flight's map needs the
    GPU. `wait` False: the caller looks for that itself (`flight_needs_gpu`)."""
    check()
    progress.report(done, total, unit, said)
    job: Job | None = getattr(_local, "job", None)
    if job is not None and job.needs_gpu and wait:
        _let_flights_go_first(job)


def inside() -> bool:
    """This is the work of a job."""
    return getattr(_local, "job", None) is not None


def give_way() -> None:
    """Between two parts of something that takes long: waits while a flight's
    map needs the GPU, as `report` does."""
    check()
    job: Job | None = getattr(_local, "job", None)
    if job is not None and job.needs_gpu:
        _let_flights_go_first(job)


def check() -> None:
    """Raises Stopped when the admin stopped the job."""
    job: Job | None = getattr(_local, "job", None)
    if job is not None and job.stop.is_set():
        raise Stopped


def next_step() -> None:
    """The step under way is complete."""
    job: Job | None = getattr(_local, "job", None)
    if job is not None:
        check()
        _advance(job.record)


def _let_flights_go_first(job: Job) -> None:
    if time.monotonic() < getattr(_local, "next_look", 0.0):
        return
    said = progress.snapshot(job.record.id, job.record.current_step)
    while True:
        job.gave_back.clear()  # before it looks: a map that begins right now waits for the next look
        why = flight_on_gpu()
        if why is None:
            break
        _give_back()
        job.gave_back.set()
        progress.at(0.0, f"Waiting: {why}")
        if job.stop.wait(LOOK_EVERY_S):
            raise Stopped
    if said:
        progress.at(0.0, said["detail"])
    _local.next_look = time.monotonic() + LOOK_EVERY_S


def flight_needs_gpu() -> bool:
    """For a job whose work another process does on the GPU: it must end that
    process now, and then call `report`, which comes back when the GPU is free."""
    job: Job | None = getattr(_local, "job", None)
    _local.next_look = 0.0
    return job is not None and flight_on_gpu() is not None


# ---------------------------------------------------------------------------
# who gets the GPU
# ---------------------------------------------------------------------------


def make_room() -> None:
    """For the map of a flight, before it looks how much memory the GPU has
    free: comes back when nothing of Training OP is on the GPU any more."""
    if flight_on_gpu() is None:
        return
    end = time.monotonic() + ROOM_WITHIN_S
    while any(job.needs_gpu and job.record.status == "PROCESSING" and not job.gave_back.is_set()
              for job in list(_jobs.values())) and time.monotonic() < end:
        time.sleep(0.1)
    _give_back()


def _give_back() -> None:
    for ask in give_back:
        ask()
    gpu.release_gpu_memory()


def flight_on_gpu() -> str | None:
    """The map of a flight that has the GPU for itself now, in words."""
    there = [flight for flight in _flights() if flight[0] not in ("crop", "training")]  # those need no GPU
    torch = gpu.cuda_torch() if there else None
    if torch is None:
        return None
    large = torch.cuda.mem_get_info()[1] >= LARGE_GPU
    for kind, step, name in there:
        if not (large and kind == "detailed" and step in ODM_STEPS):
            return f"the {queue_service.KIND_LABEL[kind].lower()} of flight {name} needs the graphics card"
    return None


def gpu_room(for_long: bool = False) -> float:
    """The bytes Training OP may take on the GPU now, without passing the limit
    (limits.py). On a large one the detailed map runs beside it, and ends with
    an error when it finds too little: its part stays free while it runs, and
    always from what is taken `for_long`, as it could begin meanwhile."""
    torch = gpu.cuda_torch()
    if torch is None:
        return 0
    free, total = torch.cuda.mem_get_info()
    beside = total >= LARGE_GPU and (for_long or any(kind == "detailed" for kind, _, _ in _flights()))
    return max(0, free - gpu.headroom_bytes(total) - (FOR_ODM if beside else 0))


def _flights() -> list[tuple[str, str | None, str]]:
    """What is being done for the flights: its kind, the step, and the flight's name."""
    db = SessionLocal()
    try:
        running = db.query(models.ProcessingJob).filter(
            models.ProcessingJob.status.in_(processing_service.WORKER_STATUSES - {"QUEUED"})).all()
        return [(queue_service.kind(job), job.current_step, job.survey.name) for job in running]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# running one
# ---------------------------------------------------------------------------


def _forget(job: Job) -> None:
    with _lock:
        if _jobs.get((job.kind, job.key)) is job:
            del _jobs[job.kind, job.key]


def _now() -> str:
    return processing_service.utcnow().isoformat(timespec="seconds")


def _advance(record: models.ProcessingJob) -> None:
    """Marks the current step complete and begins the next one, if there is one."""
    steps = json.loads(record.steps_json)
    for step in steps:
        if step["key"] == record.current_step:
            step.update(status="complete", done_at=_now())
    following = next((s for s in steps if s["status"] == "pending"), None)
    if following:
        following["started_at"] = _now()
    record.steps_json = json.dumps(steps)
    record.current_step = following["key"] if following else None
    progress.step_started(record.id, record.current_step)


def _run(job: Job, work: Callable[[], dict | None], failure: str) -> None:
    record = job.record
    if job.stop.is_set():
        return
    steps = json.loads(record.steps_json)
    steps[0]["started_at"] = _now()
    record.steps_json = json.dumps(steps)
    record.started_at, record.status = processing_service.utcnow(), "PROCESSING"
    _local.job, _local.next_look = job, 0.0
    try:
        with progress.tracking(record.id, record.current_step):
            if job.needs_gpu:
                _give_back()  # of somebody's last click
                _let_flights_go_first(job)
            job.result = work() or {}
            while record.current_step:
                _advance(record)
        status = "COMPLETED"
    except Stopped:
        log.info("training: %s of %s stopped", job.kind, job.key)
        record.status = "FAILED"
        _forget(job)
        return
    except Exception as exc:
        expected = isinstance(exc, (processing_service.FlightProblem, TrainingProblem))
        if not expected:
            log.exception("training: %s of %s", job.kind, job.key)
        record.error_message = str(exc) if expected else failure
        record.error_detail = getattr(exc, "detail", None) if expected else f"{type(exc).__name__}: {exc}"[:4000]
        steps = json.loads(record.steps_json)
        for step in steps:
            if step["key"] == record.current_step:
                step["status"] = "failed"
        record.steps_json = json.dumps(steps)
        status = "FAILED"
    finally:
        _local.job = None
        if job.needs_gpu:
            _give_back()
    record.finished_at = processing_service.utcnow()
    record.status = status  # last: whoever sees it finds the rest in place
