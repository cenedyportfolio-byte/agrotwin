"""How much of the computer AgroTwin may use while it works: a share of the RAM
and a share of the GPU's memory, 90% each unless an admin changes them on the
Settings page (saved in data/limits.json, which then wins) or they are set with
AGROTWIN_MAX_RAM_PERCENT / AGROTWIN_MAX_GPU_PERCENT.

- GPU memory: AgroTwin's own GPU work (quick map, crop health, band maps)
  leaves the rest of the card free, and torch refuses this process more than
  its share (gpu.py). OpenDroneMap in Docker can't be limited this way.
- RAM: the detailed map's container gets the RAM up to the limit, less what is
  in use when it starts, and no swap (odm_service). The quick map is made
  coarser where it would not fit (mosaic_service). A running job that finds the
  computer above the limit waits for memory, and stops when none comes back
  (progress.report).

What a computer has: its RAM, or the share it gives AgroTwin where that is
smaller (a Slurm job's --mem, a container's limit), and the first NVIDIA GPU.
"""

from __future__ import annotations

import ctypes
import json
import logging
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from app.config import settings

log = logging.getLogger(__name__)

# the shares an admin may choose, in %: less leaves too little to make a map,
# more leaves the computer too little to keep running
LOWEST, HIGHEST = 30, 95
FILE_NAME = "limits.json"
GB = 1024**3


@dataclass(frozen=True)
class Limits:
    ram_percent: int
    gpu_percent: int
    saved: bool  # chosen on the Settings page; else from the environment


@dataclass(frozen=True)
class Memory:
    total: int  # bytes
    used: int

    @property
    def percent(self) -> float:
        return 100 * self.used / self.total


def _clamp(value) -> int:
    return min(HIGHEST, max(LOWEST, int(value)))


def _defaults() -> Limits:
    return Limits(_clamp(settings.max_ram_percent), _clamp(settings.max_gpu_percent), False)


_read: tuple[int, Limits] | None = None  # the file's modification time and what it said


def get() -> Limits:
    """The limits now (read again when the file changes: the API and
    make_map.py are separate processes)."""
    global _read
    path = settings.data_dir / FILE_NAME
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return _defaults()
    if _read is None or _read[0] != stamp:
        try:
            data = json.loads(path.read_text())
            value = Limits(_clamp(data["ram_percent"]), _clamp(data["gpu_percent"]), True)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("limits: %s can't be read (%s); using the defaults", path, exc)
            value = _defaults()
        _read = (stamp, value)
    return _read[1]


def save(ram_percent: int, gpu_percent: int) -> Limits:
    from app.services.storage_service import write_atomic

    for value in (ram_percent, gpu_percent):
        if not LOWEST <= value <= HIGHEST:
            raise ValueError(f"A limit must be between {LOWEST}% and {HIGHEST}%")
    write_atomic(settings.data_dir / FILE_NAME,
                 json.dumps({"ram_percent": ram_percent, "gpu_percent": gpu_percent}, indent=2).encode())
    log.info("limits: RAM %d%%, GPU memory %d%%", ram_percent, gpu_percent)
    return get()


# ---------------------------------------------------------------------------
# the RAM
# ---------------------------------------------------------------------------


def ram() -> Memory | None:
    """The RAM AgroTwin works in, and how much of it is in use (by all
    programs). None where it can't be read (then nothing is limited)."""
    if sys.platform == "win32":
        return _windows_ram()
    if sys.platform.startswith("linux"):
        return _linux_ram()
    return None


def ram_room() -> int | None:
    """Bytes that may still be taken before the RAM in use reaches the limit (0 at it)."""
    mem = ram()
    if mem is None:
        return None
    return max(0, mem.total * get().ram_percent // 100 - mem.used)


def ram_over() -> Memory | None:
    """The RAM, when more of it than the limit is in use; else None."""
    mem = ram()
    return mem if mem is not None and mem.used * 100 > mem.total * get().ram_percent else None


def _linux_ram(root: Path = Path("/")) -> Memory | None:
    try:
        info = {}
        for line in (root / "proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            info[key] = int(value.split()[0]) * 1024
        mem = Memory(info["MemTotal"], info["MemTotal"] - info["MemAvailable"])
    except (OSError, ValueError, KeyError, IndexError):
        return None
    group = _cgroup(root)
    return group if group is not None and group.total < mem.total else mem


def _cgroup(root: Path) -> Memory | None:
    """The tightest memory limit of the control groups this process is in (a
    Slurm job, a container), with what they use; None without one. Used means
    what is not page cache that can simply be dropped."""
    try:
        lines = (root / "proc/self/cgroup").read_text().splitlines()
    except OSError:
        return None
    groups = []  # (top folder, the group's path, its limit file, its usage file, memory.stat's cache line)
    for line in lines:
        _, controllers, path = line.split(":", 2)
        if controllers == "":  # cgroup v2
            groups.append((root / "sys/fs/cgroup", path, "memory.max", "memory.current", "inactive_file"))
        elif "memory" in controllers.split(","):  # cgroup v1, as on Rocky 8
            groups.append((root / "sys/fs/cgroup/memory", path, "memory.limit_in_bytes", "memory.usage_in_bytes",
                           "total_inactive_file"))
    best = None
    for top, path, limit_file, usage_file, cache in groups:
        folder = top / path.strip("/")
        while True:
            try:
                limit = (folder / limit_file).read_text().strip()
                # "max" (v2), or a number past any real RAM (v1): no limit here
                if limit != "max" and int(limit) < 2**60:
                    stat = dict(row.split() for row in (folder / "memory.stat").read_text().splitlines())
                    used = int((folder / usage_file).read_text()) - int(stat.get(cache, 0))
                    if best is None or int(limit) < best.total:
                        best = Memory(int(limit), max(0, used))
            except (OSError, ValueError):
                pass
            if folder == top or top not in folder.parents:
                break
            folder = folder.parent
    return best


class _MemoryStatus(ctypes.Structure):  # Windows' MEMORYSTATUSEX
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def _windows_ram() -> Memory | None:
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
        return None
    return Memory(status.ullTotalPhys, status.ullTotalPhys - status.ullAvailPhys)


# ---------------------------------------------------------------------------
# the GPU, for the Settings page (the work itself asks torch: gpu.py)
# ---------------------------------------------------------------------------


def gpu() -> tuple[str, Memory] | None:
    """The first NVIDIA GPU's name and memory, from nvidia-smi: unlike torch,
    it takes none of the GPU's memory to ask."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10)
        name, total, used = (part.strip() for part in out.stdout.splitlines()[0].rsplit(",", 2))
        return name, Memory(int(total) * 2**20, int(used) * 2**20)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def status() -> dict:
    limits, mem, card = get(), ram(), gpu()
    return {
        "ram_percent": limits.ram_percent,
        "gpu_percent": limits.gpu_percent,
        "lowest": LOWEST,
        "highest": HIGHEST,
        "saved": limits.saved,
        "ram_total_bytes": mem.total if mem else None,
        "ram_used_bytes": mem.used if mem else None,
        "gpu_name": card[0] if card else None,
        "gpu_total_bytes": card[1].total if card else None,
        "gpu_used_bytes": card[1].used if card else None,
    }


def gb(n: int) -> str:
    return f"{n / GB:.1f}"
