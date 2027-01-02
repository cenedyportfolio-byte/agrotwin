"""The jobs of Training OP that run in memory (training_jobs):
- one after the other, but cutting an orthophoto doesn't wait for the AI
- each says how far it is, and what it made or why it failed
- one can be stopped, while it waits and while it runs
- what needs the graphics card lets the map of a flight go first, and that map
  begins when the card's memory is given back
- on a large card the detailed map runs beside them, and finds enough memory
- what one job left on the card is gone when the next one begins
- pictures a job works with can't be deleted meanwhile

Run (from backend/):  python -m tests.test_training_jobs
"""

import threading
import time
from pathlib import Path

from tests.training_field import raises  # first: it sets AgroTwin's folder

from app import models  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.services import gpu, job_runner, limits, processing_service, progress, training_jobs  # noqa: E402
from app.services.training_jobs import AlreadyRunning, Stopped  # noqa: E402
from app.services.training_service import TrainingProblem  # noqa: E402

init_db()
STEPS = ["training_examples", "training_label"]


def until(what, seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.01)


def ended(job) -> dict:
    until(lambda: not job.running)
    return job.to_dict()


def test_one():
    training_jobs.report(1, 2, "images")  # outside a job these do nothing
    training_jobs.next_step()
    training_jobs.check()
    go_on, shown = threading.Event(), []
    real = progress._set
    progress._set = lambda job_id, fraction, detail: (shown.append(detail), real(job_id, fraction, detail))

    def work():
        training_jobs.report(3, 10, "images")
        training_jobs.next_step()
        training_jobs.report(1.5, 10, said="round 2 of 10")
        assert go_on.wait(10)
        return {"found": 7}

    job = training_jobs.start("label", "a", STEPS, work, "It failed.")
    until(lambda: (job.to_dict()["progress"] or {}).get("detail") == "round 2 of 10")
    now = job.to_dict()
    assert now["status"] == "PROCESSING" and now["current_step"] == "training_label" and now["progress"]["step_fraction"] == 0.15
    assert [s["status"] for s in now["steps"]] == ["complete", "pending"] and now["result"] == {}
    assert shown == ["3 of 10 images", "round 2 of 10"]
    progress._set = real
    assert training_jobs.latest("label", "a") is job and training_jobs.latest("label", "b") is None
    raises(AlreadyRunning, training_jobs.start, "label", "a", STEPS, work, "It failed.")
    go_on.set()
    now = ended(job)
    assert now["status"] == "COMPLETED" and now["result"] == {"found": 7} and now["finished_at"]
    assert [s["status"] for s in now["steps"]] == ["complete"] * 2


def test_in_line():
    """The AI's jobs one at a time; cutting goes on beside them."""
    order, began, first = [], threading.Event(), threading.Event()
    a = training_jobs.start("learn", "a", STEPS, lambda: (order.append("a"), began.set(), first.wait(10)) and None, "")
    began.wait(10)
    b = training_jobs.start("enhance", "a", STEPS, lambda: order.append("b"), "")
    c = training_jobs.start("cut", "a", STEPS, lambda: order.append("c"), "")
    ended(c)
    assert order == ["a", "c"] and b.record.status == "QUEUED"
    first.set()
    assert ended(a)["status"] == ended(b)["status"] == "COMPLETED" and order == ["a", "c", "b"]


def test_stopped():
    began = threading.Event()

    def long():
        began.set()
        for i in range(10_000):
            training_jobs.report(i, 10_000)
            time.sleep(0.005)

    running = training_jobs.start("label", "s", STEPS, long, "")
    waiting = training_jobs.start("enhance", "s", STEPS, lambda: 1 / 0, "")
    began.wait(10)
    assert training_jobs.stop(waiting.record.id) and training_jobs.latest("enhance", "s") is None
    assert training_jobs.stop(running.record.id)
    until(lambda: training_jobs.latest("label", "s") is None)  # it is forgotten: no error is shown for it
    assert not training_jobs.stop(running.record.id) and not training_jobs.stop("nothing")
    done = training_jobs.start("label", "s", STEPS, lambda: None, "")  # and the same can begin again
    assert ended(done)["status"] == "COMPLETED"


def test_failed():
    def refused():
        raise TrainingProblem("There is no weed.")

    now = ended(training_jobs.start("label", "f", STEPS, refused, "The AI failed."))
    assert (now["status"], now["error_message"], now["error_detail"]) == ("FAILED", "There is no weed.", None)
    assert now["steps"][0]["status"] == "failed"
    now = ended(training_jobs.start("label", "f", STEPS, lambda: {}["x"], "The AI failed."))
    assert now["error_message"] == "The AI failed." and now["error_detail"] == "KeyError: 'x'"


def test_in_use():
    go_on, root = threading.Event(), Path("/data/Training")
    job = training_jobs.start("label", "u", STEPS, lambda: go_on.wait(10) and None, "", uses=[root / "North_RGB", root / "North_Labels"])
    for folders in ([root / "North_RGB"], [root], [root / "South_RGB", root / "North_Labels"]):
        assert "running job" in raises(TrainingProblem, training_jobs.check_unused, *folders)
    training_jobs.check_unused(root / "South_RGB", root / "North_RGB_2")
    go_on.set()
    ended(job)
    training_jobs.check_unused(root)


def test_flights_first():
    """A flight's map begins while the AI works: it waits, and goes on where it was."""
    needs: list[str | None] = [None]
    seen, more = [], threading.Event()
    real = training_jobs.flight_on_gpu, training_jobs.LOOK_EVERY_S, gpu.release_gpu_memory
    training_jobs.flight_on_gpu, training_jobs.LOOK_EVERY_S = lambda: needs[0], 0.02
    gpu.release_gpu_memory = lambda: seen.append("freed")

    def work():
        for i in range(1, 400):
            training_jobs.report(i, 400, "images")
            seen.append(i)
            if i == 20:
                needs[0] = "the detailed map of flight A needs the graphics card"
                more.set()
            time.sleep(0.005)

    try:
        job = training_jobs.start("label", "g", STEPS, work, "", needs_gpu=True)
        more.wait(10)
        until(lambda: "Waiting: the detailed map" in job.to_dict()["progress"]["detail"])
        stood = len([i for i in seen if i != "freed"])
        time.sleep(0.15)
        assert len([i for i in seen if i != "freed"]) == stood and "freed" in seen
        needs[0] = None
        until(lambda: "of 400 images" in job.to_dict()["progress"]["detail"])
        assert training_jobs.stop(job.record.id)
        until(lambda: training_jobs.latest("label", "g") is None)
        # and it can be stopped while it waits
        needs[0] = "the map of flight B needs the graphics card"
        job = training_jobs.start("label", "g", STEPS, work, "", needs_gpu=True)
        until(lambda: "flight B" in ((job.to_dict()["progress"] or {}).get("detail") or ""))
        assert training_jobs.stop(job.record.id)
        until(lambda: training_jobs.latest("label", "g") is None)
    finally:
        training_jobs.flight_on_gpu, training_jobs.LOOK_EVERY_S, gpu.release_gpu_memory = real


class Card:
    """A graphics card with this much memory."""

    def __init__(self, gigabytes: int):
        self.cuda = self
        self.size = gigabytes * 1024**3

    def mem_get_info(self):
        return self.size // 2, self.size


def flight(db) -> models.Survey:
    survey = models.Survey(field=models.Field(farm=models.Farm(name="F"), name="North"), name="June")
    db.add(survey)
    db.flush()
    return survey


def test_room():
    """A flight's map looks how much memory is free when it begins: by then the job has given its own back."""
    db = SessionLocal()
    row = processing_service.create_job(db, flight(db), processing_service.MOSAIC_STEPS)
    processing_service.queue(db, row)
    db.commit()
    in_use, seen = threading.Event(), []  # the card's memory
    real = gpu.cuda_torch, gpu.release_gpu_memory, training_jobs.LOOK_EVERY_S, training_jobs.ROOM_WITHIN_S
    gpu.cuda_torch, gpu.release_gpu_memory, training_jobs.LOOK_EVERY_S = lambda: Card(6), lambda: None, 0.1
    training_jobs.give_back.append(in_use.clear)

    def work():
        for i in range(10_000):
            training_jobs.report(i, 10_000, "images")
            in_use.set()
            time.sleep(0.01)

    def pipeline(db, job):
        for _ in range(5):
            seen.append(in_use.is_set())
            time.sleep(0.05)
        for step in processing_service.MOSAIC_STEPS:
            processing_service._complete(db, job, step)

    try:
        training_jobs.make_room()  # nothing runs: it comes back at once
        job = training_jobs.start("label", "r", STEPS, work, "", needs_gpu=True)
        until(in_use.is_set)
        job_runner._run(row.id, pipeline)
        assert seen == [False] * 5
        until(in_use.is_set)  # and then the job goes on
        assert training_jobs.stop(job.record.id)
        until(lambda: training_jobs.latest("label", "r") is None)

        # a job that doesn't react holds no flight up for long
        row.status = "PROCESSING"
        db.commit()
        go_on, training_jobs.ROOM_WITHIN_S = threading.Event(), 0.3
        gpu.cuda_torch = lambda: None
        job = training_jobs.start("label", "r", STEPS, lambda: go_on.wait(10) and None, "", needs_gpu=True)
        until(lambda: job.record.status == "PROCESSING")
        gpu.cuda_torch = lambda: Card(6)
        began = time.monotonic()
        training_jobs.make_room()
        assert 0.3 <= time.monotonic() - began < 3
        go_on.set()
        ended(job)
    finally:
        training_jobs.give_back.remove(in_use.clear)
        gpu.cuda_torch, gpu.release_gpu_memory, training_jobs.LOOK_EVERY_S, training_jobs.ROOM_WITHIN_S = real
        row.status = "COMPLETED"
        db.commit()
        db.close()


def test_empty_card():
    """What was left on the card goes before a job that needs it, and what the job left there after it."""
    given: list[str] = []
    ask = lambda: given.append("back")  # noqa: E731
    real, gpu.release_gpu_memory = gpu.release_gpu_memory, lambda: None
    training_jobs.give_back.append(ask)
    try:
        for needs, work, expected in ((False, lambda: given.append("work"), ["work"]), (True, lambda: given.append("work"), ["back", "work", "back"]),
                                      (True, lambda: given.append("work") or 1 / 0, ["back", "work", "back"])):
            given.clear()
            ended(training_jobs.start("label", "e", STEPS, work, "", needs_gpu=needs))
            assert given == expected
    finally:
        training_jobs.give_back.remove(ask)
        gpu.release_gpu_memory = real


def test_which_flights():
    """A flight's map on the GPU counts; cutting pictures, and a map that only waits, don't. OpenDroneMap leaves room on a large card."""
    db = SessionLocal()
    survey = flight(db)
    jobs = {name: processing_service.create_job(db, survey, steps) for name, steps in (
        ("full", processing_service.STEPS), ("detailed", processing_service.DETAILED_STEPS),
        ("analysis", processing_service.ANALYSIS_STEPS), ("training", processing_service.TRAINING_STEPS))}
    db.commit()
    real = gpu.cuda_torch
    try:
        for name, small, large in (("full", True, True), ("detailed", True, False), ("analysis", True, True), ("training", False, False)):
            for other in jobs.values():
                other.status = "COMPLETED"
            jobs[name].status = "QUEUED"
            db.commit()
            gpu.cuda_torch = lambda: Card(6)
            assert training_jobs.flight_on_gpu() is None
            jobs[name].status = "PROCESSING"
            db.commit()
            for size, waits in ((6, small), (24, large)):
                gpu.cuda_torch = lambda size=size: Card(size)
                said = training_jobs.flight_on_gpu()
                assert (said is not None) == waits, (name, size, said)
                assert said is None or "flight June needs the graphics card" in said
            gpu.cuda_torch = lambda: None  # no card: nobody has to wait for it
            assert training_jobs.flight_on_gpu() is None and training_jobs.gpu_room() == 0
        # the other maps AgroTwin makes of it are as fine as the free memory allows
        gpu.cuda_torch = lambda: Card(24)
        jobs["training"].status, jobs["detailed"].status = "COMPLETED", "PROCESSING"
        for step in processing_service.DETAILED_STEPS:
            jobs["detailed"].current_step = step
            db.commit()
            assert (training_jobs.flight_on_gpu() is None) == (step in ("odm_prepare", "odm_reconstruction", "odm_import")), step

        # half of each card is free. OpenDroneMap's part stays so, while it runs or for what lasts
        def room(size: int, **more) -> float:
            gpu.cuda_torch = lambda: Card(size)
            kept = size * (1 - limits.get().gpu_percent / 100)
            return round(training_jobs.gpu_room(**more) / 1024**3 + kept, 2)

        assert room(6) == room(6, for_long=True) == 3 and room(24) == room(24, for_long=True) == 6
        jobs["detailed"].status = "COMPLETED"
        db.commit()
        assert room(6, for_long=True) == 3 and room(24) == 12 and room(24, for_long=True) == 6
    finally:
        gpu.cuda_torch = real
        db.close()


def main():
    try:
        test_one()
        test_in_line()
        test_stopped()
        test_failed()
        test_in_use()
        test_flights_first()
        test_room()
        test_empty_card()
        test_which_flights()
    finally:
        training_jobs.stop_all()  # or a job would go on, and the test never end
    assert not progress._live  # nothing is left of any of them
    print("training jobs: all checks passed")


if __name__ == "__main__":
    main()
