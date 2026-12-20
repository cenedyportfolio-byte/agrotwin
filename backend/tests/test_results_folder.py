"""Each flight's results folder, data/results/<date>_<user>_<number>_<flight>/:
its name, the numbers, that flights with older maps stay where they are and
that deleting a flight removes its folder only; and OpenDroneMap's PDF report:
kept with the maps, served by the API, replaced with the map it describes,
and never the reason a finished map is lost.

Run (from backend/):  python -m tests.test_results_folder
"""

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-results-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, models  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import odm_service, processing_service, results_service  # noqa: E402
from app.services.survey_service import delete_survey_files  # noqa: E402
from tests import test_odm_service as odm_tests  # noqa: E402

init_db()


def _user(db, name, email):
    u = models.User(email=email, name=name, role="farmer", password_hash=auth.hash_password("field-test-123"), is_active=True)
    db.add(u)
    db.flush()
    return u


def _flight(db, name, user_name=None, owner=None, day=3):
    farm = models.Farm(name="f", owner_id=owner.id if owner else None)
    db.add(farm)
    db.flush()
    field = models.Field(farm_id=farm.id, name="North 40")
    db.add(field)
    db.flush()
    survey = models.Survey(field_id=field.id, name=name, user_name=user_name)
    db.add(survey)
    db.flush()
    for hour in (15, 14):  # the flight's day comes from its first photo
        db.add(models.SurveyImage(survey_id=survey.id, filename=f"{hour}.JPG", file_path=f"/x/{hour}.JPG",
                                  captured_at=datetime(2026, 6, day, hour)))
    db.commit()
    db.refresh(survey)
    return survey


def test_names():
    part = results_service.name_part
    assert part("100 ft / June", 80) == "100-ft-June"
    assert part("Flight — 10/15/2026", 80) == "Flight-—-10-15-2026"
    assert part("../../etc", 80) == "etc" and part("a\\b:c*?\"<>|$(x)'&;", 80) == "a-b-c-x"
    assert part("DJI_202606031442_013_Ditty", 80) == "DJI_202606031442_013_Ditty"
    assert part("   ", 80) == "" and part(None, 80) == ""
    assert len(part("ক" * 100, 80).encode()) <= 80


def test_folders_and_numbers(db):
    first = _flight(db, "100ft", "Rahman")
    job = processing_service.create_job(db, first)
    processing_service.start(db, job)  # any job: the website's and make_map's
    assert first.results_folder == "2026-06-03_Rahman_001_100ft"
    assert results_service.outputs_dir(first) == settings.results_dir / first.results_folder
    assert results_service.outputs_dir(first).is_dir() and results_service.outputs_dir_of(first.id) == results_service.outputs_dir(first)

    # the same flight again, also under a new name: the same folder
    first.name = "renamed"
    db.commit()
    processing_service.start(db, processing_service.create_job(db, first))
    assert first.results_folder == "2026-06-03_Rahman_001_100ft"

    # counted per user and day
    def folder(*args, **kwargs):
        return results_service.ensure_folder(db, _flight(db, *args, **kwargs)).name
    assert folder("120 ft", "Rahman") == "2026-06-03_Rahman_002_120-ft"
    assert folder("60ft", "Rahman", day=4) == "2026-06-04_Rahman_001_60ft"
    assert folder("60ft", "Md Porom_A") == "2026-06-03_Md-Porom-A_001_60ft"
    assert folder("60ft") == "2026-06-03_unknown_001_60ft"
    assert folder("60ft", owner=_user(db, "Ann", "ann@example.com")) == "2026-06-03_Ann_001_60ft"
    assert folder("60ft", owner=_user(db, None, "bob@example.com")) == "2026-06-03_bob_001_60ft"

    # a folder moved away does not free its number
    (settings.results_dir / "2026-06-03_Rahman_002_120-ft").rmdir()
    assert folder("80ft", "Rahman") == "2026-06-03_Rahman_003_80ft"


def test_flights_with_maps_stay_put(db):
    old = _flight(db, "May", "Rahman")
    maps = settings.surveys_dir / old.id / "outputs"
    maps.mkdir(parents=True)
    (maps / "orthomosaic_quick.tif").write_bytes(b"tif")
    processing_service.start(db, processing_service.create_job(db, old))
    assert old.results_folder is None and results_service.outputs_dir(old) == maps


def test_delete(db):
    gone, kept = _flight(db, "a", "Del"), _flight(db, "b", "Del")
    plain = _flight(db, "c", "Del")  # never processed: no folder
    for s in (gone, kept):
        (results_service.ensure_folder(db, s) / "orthomosaic_quick.tif").write_bytes(b"tif")
    before = len(list(settings.results_dir.iterdir()))
    delete_survey_files(plain)
    assert len(list(settings.results_dir.iterdir())) == before
    delete_survey_files(gone)
    assert not results_service.outputs_dir(gone).exists()
    assert (results_service.outputs_dir(kept) / "orthomosaic_quick.tif").exists()


def test_report_options():
    assert "--skip-report" not in odm_service.odm_args([])
    assert "--skip-report" in odm_service.odm_args([], report=False)
    settings.odm_report = False
    assert "--skip-report" in odm_service.odm_args([])
    settings.odm_report = True

    # a run cut off after the cameras moved to map coordinates, without the report's numbers
    project = _TMP / "run"
    osfm = project / "opensfm"
    assert odm_service.can_report(project)  # a new run
    osfm.mkdir(parents=True)
    assert odm_service.can_report(project)  # cut off before that point
    (osfm / "reconstruction.topocentric.json").write_text("{}")
    assert not odm_service.can_report(project)
    (osfm / "stats").mkdir()
    (osfm / "stats" / "stats.json").write_text("{}")
    assert odm_service.can_report(project)


def test_report_import_and_download(db):
    owner, other = _user(db, "Cara", "cara@example.com"), _user(db, "Dan", "dan@example.com")
    survey = _flight(db, "June", "Cara", owner=owner)
    out = results_service.ensure_folder(db, survey)
    odm = _TMP / "finished"
    (odm / "odm_report").mkdir(parents=True)
    (odm / "odm_report" / "report.pdf").write_bytes(b"%PDF-1")
    token, stranger = auth.create_session(db, owner), auth.create_session(db, other)
    db.commit()

    client = TestClient(app)  # without "with": the API's startup checks Docker
    def get(path, t=token):
        return client.get(f"/api/surveys/{survey.id}/{path}", headers={"Authorization": f"Bearer {t}"})

    assert get("report").status_code == 404 and get("availability").json()["report"] is False
    odm_service.import_run(db, survey, odm, tiles=False, mesh=False)
    res = get("report")
    assert res.status_code == 200 and res.content == b"%PDF-1" and res.headers["content-type"] == "application/pdf"
    assert "2026-06-03_Cara_001_June_report.pdf" in res.headers["content-disposition"]
    assert (out / "odm_report.pdf").exists() and get("availability").json()["report"] is True
    assert get("report", stranger).status_code == 404  # another farmer's flight
    assert client.get(f"/api/surveys/{survey.id}/report").status_code == 401

    # made again: one report, the new one; then without a report: the old one goes
    (odm / "odm_report" / "report.pdf").write_bytes(b"%PDF-2")
    odm_service.import_run(db, survey, odm, tiles=False, mesh=False)
    assert get("report").content == b"%PDF-2"
    assert sum(a.asset_type == odm_service.REPORT for a in survey.assets) == 1
    (odm / "odm_report" / "report.pdf").unlink()
    odm_service.import_run(db, survey, odm, tiles=False, mesh=False)
    assert get("report").status_code == 404 and not (out / "odm_report.pdf").exists()


def test_failed_report_keeps_the_map(db):
    survey = odm_tests._survey(db)
    project, _ = odm_service.prepare(survey)
    real = odm_service.subprocess.Popen, odm_service.shutil.which, odm_service._give_back
    odm_service.shutil.which = lambda _: "/usr/bin/docker"
    odm_service._give_back = lambda _p: None

    def run(stage):
        odm_service.subprocess.Popen = odm_tests._fake_docker([f"[INFO] Running {stage} stage", "error"], 1, make_ortho=project)
        odm_service.run(survey, project, [], lambda *a: None)

    def fails(stage):
        try:
            run(stage)
        except RuntimeError:
            return True
        return False

    try:
        assert fails("odm_report")  # no camera positions yet: the crop-health maps could not be made
        (project / "odm_report").mkdir()
        (project / "odm_report" / "shots.geojson").write_text("{}")
        assert not fails("odm_report")  # only the PDF is missing
        assert fails("odm_orthophoto")  # any other stage still counts
    finally:
        odm_service.subprocess.Popen, odm_service.shutil.which, odm_service._give_back = real


def main():
    db = SessionLocal()
    try:
        test_names()
        test_folders_and_numbers(db)
        test_flights_with_maps_stay_put(db)
        test_delete(db)
        test_report_options()
        test_report_import_and_download(db)
        test_failed_report_keeps_the_map(db)
    finally:
        db.close()
    print("results folder: all checks passed")


if __name__ == "__main__":
    main()
