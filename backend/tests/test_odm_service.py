"""The detailed-map job without running Docker: which photos ODM gets and with
which options, the project folder, stage progress and failures read from
ODM's output (a fake `docker` process), the container's RAM limit and what
running out of memory says, and that a successful quick map queues the
detailed one on its own worker while a failed one does not.

Run (from backend/):  python -m tests.test_odm_service
"""

import io
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-odm-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"  # no weather / soil / satellite lookups from tests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.services import job_runner, limits, odm_service, processing_service  # noqa: E402

init_db()


def _survey(db, n_rgb=25, rtk="FIXED"):
    farm = models.Farm(name="f")
    db.add(farm)
    db.flush()
    field = models.Field(farm_id=farm.id, name="North 40", center_lat=36.0, center_lon=-85.0)
    db.add(field)
    db.flush()
    survey = models.Survey(field_id=field.id, name="June")
    db.add(survey)
    db.flush()
    src = _TMP / "photos" / survey.id
    src.mkdir(parents=True)
    for i in range(n_rgb):
        p = src / f"DJI_{i:04d}_D.JPG"
        p.write_bytes(b"jpg" * (i + 1))
        db.add(models.SurveyImage(survey_id=survey.id, filename=p.name, file_path=str(p), band="RGB",
                                  lat=36.0, lon=-85.0, rtk_fix=rtk))
    # a band image and a photo without GPS: neither goes to ODM
    for name, band, lat in (("DJI_0000_MS_NIR.TIF", "NIR", 36.0), ("DJI_9999_D.JPG", "RGB", None)):
        p = src / name
        p.write_bytes(b"x")
        db.add(models.SurveyImage(survey_id=survey.id, filename=name, file_path=str(p), band=band, lat=lat, lon=lat))
    db.commit()
    db.refresh(survey)
    return survey


def test_photos_args_and_project(db):
    survey = _survey(db)
    assert len(odm_service.photos(survey)) == 25
    args = odm_service.odm_args(odm_service.photos(survey))
    assert "--gps-accuracy" in args and args[args.index("--gps-accuracy") + 1] == "0.05"
    assert "--dsm" in args and "--dtm" in args and "--skip-3dmodel" not in args
    plain = _survey(db, n_rgb=25, rtk=None)
    assert "--gps-accuracy" not in odm_service.odm_args(odm_service.photos(plain))

    project, chosen = odm_service.prepare(survey)
    assert project == settings.surveys_dir / survey.id / "odm"
    names = sorted(p.name for p in (project / "images").iterdir())
    assert len(names) == 25 and "DJI_9999_D.JPG" not in names and not any(n.endswith(".TIF") for n in names)
    (project / "images" / "leftover.JPG").write_bytes(b"old")
    odm_service.prepare(survey)  # again: stale files go, the others stay
    assert not (project / "images" / "leftover.JPG").exists()

    gpus_default = settings.odm_gpus  # True on a machine with an NVIDIA driver
    settings.odm_gpus = False
    cmd = odm_service.docker_command(survey.id, project, args)
    assert cmd[:2] == ["docker", "run"] and f"{project.resolve()}:/datasets/code" in cmd and "--gpus" not in cmd
    settings.odm_gpus = True
    assert "--gpus" in odm_service.docker_command(survey.id, project, args)
    settings.odm_gpus = gpus_default


def test_wants_detailed_map(db):
    survey = _survey(db)
    settings.odm_enabled = False
    assert not odm_service.wants_detailed_map(survey)
    settings.odm_enabled = True
    assert odm_service.wants_detailed_map(survey)
    small = _survey(db, n_rgb=5)
    assert not odm_service.wants_detailed_map(small)
    db.add(models.SurveyAsset(survey_id=survey.id, asset_type="orthomosaic", file_path="x.tif", format="tif",
                              source=odm_service.SOURCE))
    db.commit()
    db.refresh(survey)
    assert not odm_service.wants_detailed_map(survey)  # already has one


class _FakeProc:
    def __init__(self, lines, code):
        self.stdout = io.StringIO("".join(f"{line}\n" for line in lines))
        self._code = code

    def wait(self):
        return self._code

    def poll(self):
        return self._code

    def kill(self):
        pass


def _fake_docker(lines, code, make_ortho=None):
    def popen(cmd, **kwargs):
        if make_ortho is not None:
            (make_ortho / "odm_orthophoto").mkdir(parents=True, exist_ok=True)
            (make_ortho / "odm_orthophoto" / "odm_orthophoto.tif").write_bytes(b"tif")
        return _FakeProc(lines, code)
    return popen


def test_run_progress_and_failures(db):
    survey = _survey(db)
    project, chosen = odm_service.prepare(survey)
    args = odm_service.odm_args(chosen)
    real_popen, real_which, real_give = odm_service.subprocess.Popen, odm_service.shutil.which, odm_service._give_back
    odm_service.shutil.which = lambda _: "/usr/bin/docker"
    odm_service._give_back = lambda _p: None
    try:
        seen, marked = [], []
        inner = _fake_docker(
            ["[INFO] Running dataset stage", "[INFO] Running opensfm stage", "noise", "[INFO] Running odm_orthophoto stage"],
            0, make_ortho=project)

        def popen(cmd, **kwargs):
            marked.append((project / odm_service.RUNNING_MARK).exists())
            return inner(cmd, **kwargs)

        odm_service.subprocess.Popen = popen
        odm_service.run(survey, project, args, lambda i, n, words: seen.append((i, n, words)))
        assert [s[0] for s in seen] == [1, 4, 11] and seen[1][2] == "matching the photos" and seen[0][1] == 13
        assert "Running opensfm stage" in (project / "agrotwin_odm.log").read_text()
        # marked while ODM ran, gone once it ended: the next run starts clean rather than resuming
        assert marked == [True] and not (project / odm_service.RUNNING_MARK).exists()

        (project / "odm_orthophoto" / "odm_orthophoto.tif").unlink()
        odm_service.subprocess.Popen = _fake_docker(["[ERROR] No reconstructions available"], 1)
        try:
            odm_service.run(survey, project, args, lambda *a: None)
            raise AssertionError("should fail")
        except processing_service.FlightProblem as exc:
            assert "overlap" in str(exc) and "No reconstructions" in exc.detail
        assert not (project / odm_service.RUNNING_MARK).exists()  # a failed run is not resumed either

        odm_service.subprocess.Popen = _fake_docker(["docker: Error response from daemon"], 125)
        try:
            odm_service.run(survey, project, args, lambda *a: None)
            raise AssertionError("should fail")
        except odm_service.OdmUnavailable:
            pass

        odm_service.subprocess.Popen = _fake_docker(["[INFO] all fine"], 0)  # but no orthophoto written
        try:
            odm_service.run(survey, project, args, lambda *a: None)
            raise AssertionError("should fail")
        except RuntimeError as exc:
            assert "without an orthophoto" in str(exc)
    finally:
        odm_service.subprocess.Popen, odm_service.shutil.which, odm_service._give_back = real_popen, real_which, real_give


def test_rerun_starts_clean_next_to_the_current_map(db):
    """ODM resumes only a run that was cut off. A run that ended (finished or
    failed) is started again from scratch - ODM resuming a finished,
    disk-optimised run failed at the dense step - and next to an imported
    detailed map, which stays whole until the new run has been made."""
    survey = _survey(db)
    live, nxt, old = odm_service.project_dir(survey.id), odm_service.next_dir(survey.id), None

    # no project yet, then one whose run ended: ODM's leftovers go, photo copies and log stay
    assert odm_service.run_folder(survey) == (live, False)
    project, _ = odm_service.prepare(survey, live)
    (project / "opensfm").mkdir()
    (project / "opensfm" / "reconstruction.json").write_text("{}")
    (project / "cameras.json").write_text("{}")
    (project / "agrotwin_odm.log").write_text("earlier run")
    assert odm_service.run_folder(survey) == (live, False)
    assert sorted(p.name for p in live.iterdir()) == ["agrotwin_odm.log", "images"]

    # cut off mid-run (the API restarted): the mark is still there, so ODM resumes it
    (live / "opensfm").mkdir()
    (live / odm_service.RUNNING_MARK).write_text("x")
    assert odm_service.run_folder(survey) == (live, True) and (live / "opensfm").exists()
    (live / odm_service.RUNNING_MARK).unlink()

    # a detailed map is imported from odm/: a new run works in odm-next/, odm/ is left alone
    (live / "odm_orthophoto").mkdir()
    (live / "odm_orthophoto" / "odm_orthophoto.tif").write_bytes(b"old")
    db.add(models.SurveyAsset(survey_id=survey.id, asset_type="orthomosaic", file_path=str(_TMP / "o.tif"),
                              format="tif", source=odm_service.SOURCE))
    db.commit()
    db.refresh(survey)
    folder, resume = odm_service.run_folder(survey)
    assert (folder, resume) == (nxt, False)
    assert (live / "odm_orthophoto" / "odm_orthophoto.tif").read_bytes() == b"old" and (live / "opensfm").exists()
    assert not (live / "images").exists()  # odm/'s photo copies: nothing reads them after an import
    project, chosen = odm_service.prepare(survey, folder)
    assert project == nxt and len(list((nxt / "images").iterdir())) == len(chosen)
    (nxt / "odm_orthophoto").mkdir()
    (nxt / "odm_orthophoto" / "odm_orthophoto.tif").write_bytes(b"new")

    # interrupted there: resumed there
    (nxt / odm_service.RUNNING_MARK).write_text("x")
    assert odm_service.run_folder(survey) == (nxt, True)
    (nxt / odm_service.RUNNING_MARK).unlink()

    # made: odm-next/ becomes odm/, the old run waits in odm-old/ until the new one is imported
    assert odm_service.promote_run(survey.id, nxt) == live and not nxt.exists()
    old = live.with_name("odm-old")
    assert (live / "odm_orthophoto" / "odm_orthophoto.tif").read_bytes() == b"new"
    assert (old / "odm_orthophoto" / "odm_orthophoto.tif").read_bytes() == b"old"
    odm_service.drop_old_run(survey.id)
    assert not old.exists() and odm_service.promote_run(survey.id, live) == live


def test_automatic_switch(db):
    """AGROTWIN_ODM_ENABLED not set: detailed maps follow the Docker + GPU check;
    a "no" is checked again after a few minutes, a "yes" holds; the setting wins."""
    saved, real = settings.odm_enabled, odm_service.docker_gpu_check
    calls = []

    def answer(on, why):
        def check():
            calls.append(on)
            return on, why
        return check

    try:
        settings.odm_enabled = None
        odm_service._auto.update(on=False, why="checking", at=None)
        odm_service.docker_gpu_check = answer(False, "Docker is installed but not running - start Docker Desktop")
        assert odm_service.detailed_maps_status() == (False, "Docker is installed but not running - start Docker Desktop")
        assert not odm_service.wants_detailed_map(_survey(db)) and len(calls) == 1  # not checked again at once
        odm_service.docker_gpu_check = answer(True, "Docker can use the NVIDIA GeForce RTX 4090")
        odm_service._auto["at"] -= odm_service.RECHECK_S + 1  # a few minutes later: Docker Desktop is up
        assert odm_service.wants_detailed_map(_survey(db)) and len(calls) == 2
        odm_service._auto["at"] -= 100 * odm_service.RECHECK_S  # a "yes" is not checked again
        assert odm_service.detailed_maps_on() and len(calls) == 2
        settings.odm_enabled = False  # AGROTWIN_ODM_ENABLED decides when it is set
        assert odm_service.detailed_maps_status() == (False, odm_service.SET_BY_ENV) and len(calls) == 2
        # a request never waits for the check: the last answer stands, the check runs behind
        settings.odm_enabled = None
        odm_service._auto.update(on=False, why="checking", at=None)
        docker_answers = threading.Event()

        def slow_check():
            docker_answers.wait(10)  # Docker taking its time
            return True, "Docker can use the GPU"

        odm_service.docker_gpu_check = slow_check
        assert odm_service.detailed_maps_status(wait=False) == (False, "checking")
        docker_answers.set()
        for _ in range(250):
            if odm_service._auto["on"]:
                break
            time.sleep(0.02)
        assert odm_service.detailed_maps_status(wait=False) == (True, "Docker can use the GPU")
    finally:
        settings.odm_enabled, odm_service.docker_gpu_check = saved, real


def _jpeg_with_maker_note(path: Path) -> None:
    """A JPEG with EXIF like a DJI M3M photo: Make DJI, and in the Exif IFD a
    15-byte MakerNote between ExifVersion and FlashpixVersion."""
    import numpy as np
    from PIL import Image

    exif = Image.Exif()
    exif[0x010F] = "DJI"
    exif[0x0110] = "M3M"
    ifd = exif.get_ifd(0x8769)
    ifd[0x9000] = b"0230"
    ifd[0x927C] = b"[ae_dbg_info:]"[:15].ljust(15, b"\0")
    ifd[0xA000] = b"0100"
    Image.fromarray(np.random.default_rng(0).integers(0, 255, (64, 96, 3), dtype=np.uint8)).save(path, exif=exif, quality=90)


def test_photo_copies_hide_maker_note():
    """ODM's copy of a photo: the MakerNote relabelled (ODM 3.6.2's exifread
    fails on some DJI ones), nothing else changed; the original untouched,
    even when the old copy was a hard link to it."""
    import hashlib

    import numpy as np
    from PIL import Image

    folder = _TMP / "makernote"
    folder.mkdir()
    src, dst = folder / "DJI_0150_D.JPG", folder / "copy.JPG"
    _jpeg_with_maker_note(src)
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    pos, order, unused = odm_service.maker_note_entry(src.read_bytes())
    # Pillow writes big-endian EXIF ("MM"); DJI's photos are little-endian ("II")
    assert order in ("<", ">") and 0x927C < unused < 0xA000

    odm_service.copy_for_odm(src, dst)
    a, b = src.read_bytes(), dst.read_bytes()
    assert hashlib.sha256(a).hexdigest() == before  # the original photo is not touched
    assert len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 2  # only the tag number
    assert odm_service.maker_note_entry(b) is None
    with Image.open(dst) as copy, Image.open(src) as orig:
        ifd = copy.getexif().get_ifd(0x8769)
        assert 0x927C not in ifd and ifd[0x9000] == b"0230" and ifd[0xA000] == b"0100"
        assert copy.getexif()[0x010F] == "DJI"
        assert np.array_equal(np.asarray(copy), np.asarray(orig))  # same pixels, not re-encoded
    assert odm_service.odm_copy_is_current(src, dst)

    # an older AgroTwin hard-linked the photo into ODM's folder: replaced, never written through
    linked = folder / "linked.JPG"
    try:
        os.link(src, linked)
    except OSError:
        return  # no hard links on this disk (exFAT): nothing to check
    assert not odm_service.odm_copy_is_current(src, linked)
    odm_service.copy_for_odm(src, linked)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before
    assert not os.path.samefile(src, linked) and odm_service.maker_note_entry(linked.read_bytes()) is None

    # not a JPEG, or no MakerNote: copied as it is
    plain = folder / "plain.JPG"
    plain.write_bytes(b"not a jpeg")
    odm_service.copy_for_odm(plain, folder / "plain-copy.JPG")
    assert (folder / "plain-copy.JPG").read_bytes() == b"not a jpeg"


def test_odm_runs_features_on_the_gpu():
    """With the GPU image, ODM extracts features on the GPU only for plain SIFT
    (its default DSP-SIFT runs on the CPU)."""
    saved = settings.odm_gpus
    try:
        settings.odm_gpus = True
        args = odm_service.odm_args([])
        assert args[args.index("--feature-type") + 1] == "sift"
        settings.odm_gpus = False
        assert "--feature-type" not in odm_service.odm_args([])
    finally:
        settings.odm_gpus = saved


def test_quick_map_queues_detailed(db):
    settings.odm_enabled = True
    survey = _survey(db)
    submitted = []
    real_submit = job_runner.submit
    job_runner.submit = lambda job_id, pipeline, queue="quick": submitted.append((job_id, pipeline, queue))
    try:
        # a quick pipeline that succeeds: the detailed map follows, on its own worker
        job = processing_service.create_job(db, survey)
        db.commit()
        job_runner._run(job.id, lambda db_, job_: [processing_service.mark_step_complete(db_, job_, s)
                                                  for s in processing_service.STEPS])
        assert len(submitted) == 1 and submitted[0][2] == "detailed"
        assert submitted[0][1] is processing_service.run_detailed_pipeline
        detailed = db.get(models.ProcessingJob, submitted[0][0])
        assert processing_service.is_detailed(detailed)

        # a detailed job failing for an unexpected reason: the farmer gets plain words, staff the cause
        db.refresh(detailed)

        def boom(db_, job_):
            raise KeyError("odm_orthophoto")
        job_runner._run(detailed.id, boom)
        db.expire_all()
        detailed = db.get(models.ProcessingJob, detailed.id)
        assert detailed.status == "FAILED" and detailed.error_message == processing_service.DETAILED_FAILURE
        assert "KeyError" in detailed.error_detail
        assert db.get(models.Survey, survey.id).status != "FAILED"  # the quick results stay

        # a quick pipeline that fails: no detailed map
        other = _survey(db)
        submitted.clear()
        job = processing_service.create_job(db, other)
        db.commit()

        def flight_problem(db_, job_):
            raise processing_service.FlightProblem("Too few photos")
        job_runner._run(job.id, flight_problem)
        assert submitted == []
        db.expire_all()
        failed = db.get(models.ProcessingJob, job.id)
        assert failed.error_message == "Too few photos" and failed.error_detail is None
    finally:
        job_runner.submit = real_submit


def test_memory_limit(db):
    survey = _survey(db)
    project, chosen = odm_service.prepare(survey)
    args = odm_service.odm_args(chosen)
    real = (odm_service.subprocess.Popen, odm_service.shutil.which, odm_service._give_back, limits.ram_room, limits.ram)
    odm_service.shutil.which = lambda _: "/usr/bin/docker"
    odm_service._give_back = lambda _p: None
    commands = []

    def docker(lines, code):
        inner = _fake_docker(lines, code, make_ortho=project)

        def popen(cmd, **kwargs):
            commands.append(cmd)
            return inner(cmd, **kwargs)
        return popen

    def fails(lines, code, words):
        odm_service.subprocess.Popen = docker(lines, code)
        try:
            odm_service.run(survey, project, args, lambda *a: None)
            raise AssertionError("should fail")
        except processing_service.FlightProblem as exc:
            assert all(w in str(exc) for w in words), str(exc)

    try:
        # the RAM up to the limit, less what is in use: 6 GB here, and no swap
        limits.ram_room = lambda: 6 * 2**30
        odm_service.subprocess.Popen = docker(["[INFO] Running odm_orthophoto stage"], 0)
        odm_service.run(survey, project, args, lambda *a: None)
        cmd = commands[-1]
        assert cmd[cmd.index("--memory") + 1] == "6144m" and cmd[cmd.index("--memory-swap") + 1] == "6144m"
        assert cmd.index("--memory") < cmd.index(odm_service.settings.odm_image)  # a docker option, not ODM's

        # killed at the limit (137), or a step that could not get memory: said so, with the limit
        fails(["[INFO] Running openmvs stage", "Killed"], 137, ["ran out of memory", "6.0 GB", "Settings"])
        fails(["terminate called after throwing an instance of 'std::bad_alloc'"], 134, ["ran out of memory"])
        fails(["[ERROR] Child returned 137"], 1, ["ran out of memory"])
        fails(["RuntimeError: CUDA error: out of memory"], 1, ["GPU memory"])

        # too little left to start: not started at all
        limits.ram_room = lambda: 2**30
        limits.ram = lambda: limits.Memory(32 * 2**30, 28 * 2**30)
        n = len(commands)
        fails([], 0, ["Not enough free memory", "28.0 of 32.0 GB", "90%"])
        assert len(commands) == n

        # where the RAM can't be read: no limit
        limits.ram_room = lambda: None
        odm_service.subprocess.Popen = docker(["[INFO] Running odm_orthophoto stage"], 0)
        odm_service.run(survey, project, args, lambda *a: None)
        assert "--memory" not in commands[-1]
    finally:
        (odm_service.subprocess.Popen, odm_service.shutil.which, odm_service._give_back, limits.ram_room,
         limits.ram) = real


def main():
    db = SessionLocal()
    try:
        test_photos_args_and_project(db)
        test_wants_detailed_map(db)
        test_rerun_starts_clean_next_to_the_current_map(db)
        test_automatic_switch(db)
        test_photo_copies_hide_maker_note()
        test_odm_runs_features_on_the_gpu()
        test_run_progress_and_failures(db)
        test_memory_limit(db)
        test_quick_map_queues_detailed(db)
    finally:
        db.close()
    print("odm_service: all checks passed")


if __name__ == "__main__":
    main()
