"""The progress bar's numbers: live progress of the step under way (nested
parts, reports, never backwards, nothing outside a job), the job's overall
percentage from the step weights, and a real tile build reporting through it
without GDAL's INIT_DEST warning.

Run (from backend/):  python -m tests.test_progress
"""

import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-progress-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import processing_service, progress  # noqa: E402


def test_parts_and_reports():
    # outside a job every call is a no-op
    progress.report(1, 2, "photos")
    progress.at(0.5)
    with progress.part(0.0, 0.5, "x"):
        pass
    assert progress.snapshot("job1", "generating_orthomosaic") is None

    with progress.tracking("job1", "generating_orthomosaic"):
        assert progress.snapshot("job1", "generating_orthomosaic") == {"fraction": 0.0, "detail": None}
        assert progress.snapshot("job1", "ai_analysis") is None  # another step: nothing to say
        with progress.part(0.0, 0.5):
            with progress.part(0.0, 0.2, "Placing the photos on the map"):
                progress.report(340, 850, "photos")
                live = progress.snapshot("job1", "generating_orthomosaic")
                assert abs(live["fraction"] - 0.5 * 0.2 * 340 / 850) < 1e-9
                assert live["detail"] == "Placing the photos on the map - 340 of 850 photos"
            # leaving a part: its end is reached
            assert abs(progress.snapshot("job1", "generating_orthomosaic")["fraction"] - 0.1) < 1e-9
            with progress.part(0.2, 1.0, "Making the crop-health maps"):
                progress.at(0.5)
                assert abs(progress.snapshot("job1", "generating_orthomosaic")["fraction"] - 0.3) < 1e-9
                progress.report(1, 10, "photos")  # behind the last report: the bar does not go back
                assert abs(progress.snapshot("job1", "generating_orthomosaic")["fraction"] - 0.3) < 1e-9
        progress.step_started("job1", "ai_analysis")
        assert progress.snapshot("job1", "generating_orthomosaic") is None
        assert progress.snapshot("job1", "ai_analysis") == {"fraction": 0.0, "detail": None}
        progress.step_started("other-job", "x")  # a job not tracked on this thread is left alone
        assert progress.snapshot("other-job", "x") is None
    assert progress.snapshot("job1", "ai_analysis") is None  # forgotten when the job ends


def _job(steps_done: list[str], current: str | None, status: str = "GENERATING_ORTHOMOSAIC"):
    steps = [{"key": k, "label": k, "status": "complete" if k in steps_done else "pending"}
             for k in processing_service.STEPS]
    return SimpleNamespace(id="job2", steps_json=json.dumps(steps), current_step=current, status=status)


def test_job_percent():
    first = ["images_uploaded", "metadata_extracted", "processing_field"]
    job = _job(first, "generating_orthomosaic")
    assert processing_service.job_progress(job) == {"percent": 1.0, "step_fraction": None, "detail": None}
    with progress.tracking("job2", "generating_orthomosaic"):
        progress.at(0.5)
        p = processing_service.job_progress(job)
        assert p["percent"] == round(100 * (1 + 81 * 0.5) / 100, 1) and p["step_fraction"] == 0.5
    job = _job(first + ["generating_orthomosaic"], "ai_analysis", "GENERATING_ANALYSIS")
    assert processing_service.job_progress(job)["percent"] == 82.0
    job = _job(processing_service.STEPS, None, "COMPLETED")
    assert processing_service.job_progress(job)["percent"] == 100.0


def test_tiles_report_without_gdal_warning(tmp: Path):
    import rasterio
    from rasterio.transform import from_origin

    from app.services import tile_service

    warnings = []

    class Grab(logging.Handler):
        def emit(self, record):
            warnings.append(record.getMessage())

    logging.getLogger("rasterio._err").addHandler(Grab())
    src = tmp / "rgb.tif"
    rgb = np.random.default_rng(0).integers(1, 255, (3, 600, 800), dtype=np.uint8)
    rgb[:, :200, :300] = 0  # an empty corner: the warp fills it, alpha 0
    with rasterio.open(src, "w", driver="GTiff", width=800, height=600, count=3, dtype="uint8", nodata=0,
                       crs="EPSG:32616", transform=from_origin(500000, 4000000, 0.05, 0.05)) as dst:
        dst.write(rgb)
    with progress.tracking("job3", "generating_orthomosaic"):
        with progress.part(0.0, 0.5, "Drawing the map for the viewer"):
            tile_service.build_xyz_tiles(src, tmp / "tiles", "orthomosaic")
        assert abs(progress.snapshot("job3", "generating_orthomosaic")["fraction"] - 0.5) < 1e-9
    assert any((tmp / "tiles").rglob("*.webp")) or any((tmp / "tiles").rglob("*.png")), "no tiles written"
    assert not [w for w in warnings if "INIT_DEST" in w], warnings[:1]


def main():
    test_parts_and_reports()
    test_job_percent()
    with tempfile.TemporaryDirectory() as d:
        test_tiles_report_without_gdal_warning(Path(d))
    print("progress: all checks passed")


if __name__ == "__main__":
    main()
