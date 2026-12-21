"""The limits on RAM and GPU memory (limits.py): saved and default values,
reading the RAM (also a Slurm job's or a container's share), the GPU's share,
the quick map made coarser when it would not fit, a job that waits for memory
and then stops, and the Settings page's API. The detailed map's container
limit is tested in test_odm_service.

Run (from backend/):  python -m tests.test_limits
"""

import ctypes
import json
import os
import sys
import tempfile
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-limits-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, models  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import gpu, job_runner, limits, mosaic_service, processing_service, progress  # noqa: E402

init_db()
GiB = 2**30


def test_saved_and_defaults():
    path = settings.data_dir / limits.FILE_NAME
    assert limits.get() == limits.Limits(90, 90, False)
    real = settings.max_ram_percent, settings.max_gpu_percent
    try:
        settings.max_ram_percent, settings.max_gpu_percent = 80, 120  # from the environment: kept within 30-95
        assert limits.get() == limits.Limits(80, 95, False)
    finally:
        settings.max_ram_percent, settings.max_gpu_percent = real
    assert limits.save(70, 85) == limits.Limits(70, 85, True)
    assert json.loads(path.read_text()) == {"ram_percent": 70, "gpu_percent": 85}
    for bad in ((29, 80), (80, 96)):
        try:
            limits.save(*bad)
            raise AssertionError("should refuse")
        except ValueError:
            pass
    assert limits.get().ram_percent == 70
    time.sleep(0.01)
    path.write_text("{not json")  # damaged: the defaults, not a failure
    assert limits.get() == limits.Limits(90, 90, False)
    path.unlink()
    assert limits.get().saved is False


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_reading_the_ram():
    meminfo = f"MemTotal: {32 * 2**20} kB\nMemFree: 1000 kB\nMemAvailable: {20 * 2**20} kB\n"
    plain = _write(_TMP / "plain", {"proc/meminfo": meminfo, "proc/self/cgroup": "0::/user.slice/user-1000.slice\n",
                                    "sys/fs/cgroup/user.slice/memory.max": "max\n"})
    assert limits._linux_ram(plain) == limits.Memory(32 * GiB, 12 * GiB)

    # a Slurm job on cgroup v2: its limit is on the job, not on its step
    job = "sys/fs/cgroup/system.slice/slurmstepd.scope/job_1"
    v2 = _write(_TMP / "v2", {
        "proc/meminfo": meminfo, "proc/self/cgroup": "0::/system.slice/slurmstepd.scope/job_1/step_0/user/task_0\n",
        f"{job}/memory.max": str(16 * GiB), f"{job}/memory.current": str(9 * GiB),
        f"{job}/memory.stat": f"anon 1\ninactive_file {GiB}\n", f"{job}/step_0/memory.max": "max\n"})
    assert limits._linux_ram(v2) == limits.Memory(16 * GiB, 8 * GiB)

    # cgroup v1, as on Rocky 8: "no limit" is a huge number
    job = "sys/fs/cgroup/memory/slurm/uid_1/job_2"
    v1 = _write(_TMP / "v1", {
        "proc/meminfo": meminfo, "proc/self/cgroup": "12:memory:/slurm/uid_1/job_2/step_0\n3:cpu,cpuacct:/slurm\n",
        f"{job}/memory.limit_in_bytes": str(8 * GiB), f"{job}/memory.usage_in_bytes": str(5 * GiB),
        f"{job}/memory.stat": f"cache 9\ntotal_inactive_file {GiB}\n",
        f"{job}/step_0/memory.limit_in_bytes": "9223372036854771712\n"})
    assert limits._linux_ram(v1) == limits.Memory(8 * GiB, 4 * GiB)

    # a limit above the RAM is no limit
    big = _write(_TMP / "big", {"proc/meminfo": meminfo, "proc/self/cgroup": "0::/\n", "sys/fs/cgroup/memory.max": str(64 * GiB),
                                "sys/fs/cgroup/memory.current": "1", "sys/fs/cgroup/memory.stat": "inactive_file 0\n"})
    assert limits._linux_ram(big) == limits.Memory(32 * GiB, 12 * GiB)
    assert limits._linux_ram(_TMP / "nothing") is None
    assert ctypes.sizeof(limits._MemoryStatus) == 64  # Windows' MEMORYSTATUSEX, the same layout here

    mem = limits.ram()
    if sys.platform.startswith("linux"):
        assert mem is not None and 0 < mem.used < mem.total
    real = limits.ram
    try:
        limits.ram = lambda: limits.Memory(100 * GiB, 60 * GiB)
        assert limits.ram_room() == 30 * GiB and limits.ram_over() is None
        limits.ram = lambda: limits.Memory(100 * GiB, 91 * GiB)
        assert limits.ram_room() == 0 and limits.ram_over().percent == 91
        limits.ram = lambda: None
        assert limits.ram_room() is None and limits.ram_over() is None
    finally:
        limits.ram = real


def test_gpu_share():
    assert gpu.headroom_bytes(16 * GiB) == 16 * GiB // 10
    limits.save(70, 50)
    try:
        assert gpu.headroom_bytes(16 * GiB) == 8 * GiB
        torch = gpu.cuda_torch()
        if torch is None:
            print("  (no CUDA GPU here: torch's share not checked)")
            return
        total = torch.cuda.mem_get_info()[1]
        for share in (50, 90):  # torch refuses more than the share, before it asks the GPU for anything
            limits.save(70, share)
            gpu.cuda_torch()
            try:
                torch.empty(int(total * (share + 3) / 100), dtype=torch.uint8, device="cuda")
                raise AssertionError("should be refused")
            except torch.cuda.OutOfMemoryError:
                pass
        small = torch.empty(64 * 2**20, dtype=torch.uint8, device="cuda")  # within it: fine
        del small
        gpu.release_gpu_memory()
    finally:
        (settings.data_dir / limits.FILE_NAME).unlink()
        gpu.cuda_torch()


def test_quick_map_fits():
    # 100 photos 30 m apart, from 30 m up: about 330 m across
    geoms = {f"{i}": mosaic_service.FrameGeom(east=500_000 + 30 * (i % 10), north=4_000_000 + 30 * (i // 10),
                                              heading_deg=0, agl_m=30, focal_px=3700, cx=2640, cy=1978)
             for i in range(100)}
    real = limits.ram_room
    try:
        limits.ram_room = lambda: None  # unknown: only the size cap
        gsd, _, _, w, h = mosaic_service._grid_that_fits(geoms, 0.01, 8, 500_000_000)
        assert abs(w * h / 500_000_000 - 1) < 0.05 and gsd > 0.01
        limits.ram_room = lambda: 64 * GiB  # room for all of it at 1 cm
        assert mosaic_service._grid_that_fits(geoms, 0.01, 8)[0] == 0.01
        limits.ram_room = lambda: GiB  # 1 GB left: 134 million pixels of 8 bytes
        gsd, _, _, w, h = mosaic_service._grid_that_fits(geoms, 0.01, 8)
        assert abs(w * h * 8 / GiB - 1) < 0.05
        limits.ram_room = lambda: 0  # nothing left: as coarse as it gets, the job then waits for memory
        _, _, _, w, h = mosaic_service._grid_that_fits(geoms, 0.01, 24)
        assert abs(w * h / mosaic_service.MIN_MAP_PIXELS - 1) < 0.05
    finally:
        limits.ram_room = real


def test_job_waits_for_memory(db):
    real = limits.ram_over, progress.MEMORY_RETRY_S, progress.MEMORY_WAIT_S
    full = limits.Memory(32 * GiB, 30 * GiB)
    answers = []
    limits.ram_over = lambda: answers.pop(0) if answers else None
    progress.MEMORY_RETRY_S = 0.01
    try:
        # over the limit for a while, then free again: the job carries on, and says what it did
        answers[:] = [full, full, full]
        with progress.tracking("job-1", "mosaic"):
            progress._local.next_memory_check = 0.0
            with progress.part(0.0, 1.0, "Placing the photos on the map"):
                progress.report(1, 4, "photos")
                assert answers == [] and progress.snapshot("job-1", "mosaic")["detail"].endswith("1 of 4 photos")

        # it stays over the limit: the job stops with a message
        progress.MEMORY_WAIT_S = 0.05
        limits.ram_over = lambda: full
        farm = models.Farm(name="f")
        db.add(farm)
        db.flush()
        field = models.Field(farm_id=farm.id, name="North 40")
        db.add(field)
        db.flush()
        survey = models.Survey(field_id=field.id, name="June")
        db.add(survey)
        db.commit()
        job = processing_service.create_job(db, survey, processing_service.ANALYSIS_STEPS)
        processing_service.queue(db, job)
        db.commit()

        def pipeline(db, job):
            progress._local.next_memory_check = 0.0
            progress.report(1, 2, "photos")
            raise AssertionError("should have stopped")

        job_runner._run(job.id, pipeline)
        db.expire_all()
        job = db.get(models.ProcessingJob, job.id)
        assert job.status == "FAILED" and "memory" in job.error_message and "30.0 of 32.0 GB" in job.error_message
    finally:
        limits.ram_over, progress.MEMORY_RETRY_S, progress.MEMORY_WAIT_S = real


def test_api(db):
    def user(name, role):
        u = models.User(email=f"{name}@example.com", name=name, role=role, is_active=True,
                        password_hash=auth.hash_password("field-test-123"))
        db.add(u)
        db.flush()
        return u

    people = [user("ada", "admin"), user("sam", "operator"), user("ann", "farmer")]
    tokens = {u.name: auth.create_session(db, u) for u in people}
    db.commit()
    client = TestClient(app)  # without "with": the API's startup checks Docker

    def call(method, who, body=None):
        return client.request(method, "/api/limits", json=body, headers={"Authorization": f"Bearer {tokens[who]}"})

    got = call("GET", "ada").json()
    assert got["ram_percent"] == 90 and got["gpu_percent"] == 90 and not got["saved"]
    assert (got["lowest"], got["highest"]) == (30, 95)
    if sys.platform.startswith("linux"):
        assert 0 < got["ram_used_bytes"] < got["ram_total_bytes"]
    assert (got["gpu_name"] is None) == (got["gpu_total_bytes"] is None)
    assert {call("GET", who).status_code for who in ("sam", "ann")} == {403}
    assert client.get("/api/limits").status_code == 401
    assert call("PUT", "sam", {"ram_percent": 80, "gpu_percent": 80}).status_code == 403
    for bad in ({"ram_percent": 96, "gpu_percent": 80}, {"ram_percent": 80, "gpu_percent": 29}, {"ram_percent": 80}):
        assert call("PUT", "ada", bad).status_code == 422
    saved = call("PUT", "ada", {"ram_percent": 75, "gpu_percent": 85}).json()
    assert (saved["ram_percent"], saved["gpu_percent"], saved["saved"]) == (75, 85, True)
    assert limits.get() == limits.Limits(75, 85, True)
    (settings.data_dir / limits.FILE_NAME).unlink()


def main():
    db = SessionLocal()
    try:
        test_saved_and_defaults()
        test_reading_the_ram()
        test_gpu_share()
        test_quick_map_fits()
        test_job_waits_for_memory(db)
        test_api(db)
    finally:
        db.close()
    print("limits: all checks passed")


if __name__ == "__main__":
    main()
