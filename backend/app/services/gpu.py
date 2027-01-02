"""Shared helpers for the GPU-first processing paths.

Every heavy stage follows the same shape: decode/read on a pool of CPU
threads (JPEG decoding and WebP encoding are CPU-only on a GeForce card —
nvJPEG measured no faster than libjpeg here — but they scale ~6-11x across
threads because Pillow releases the GIL), and do the per-pixel math on the
GPU with torch, falling back to numpy when CUDA is unavailable.
"""

from __future__ import annotations

import ctypes
import glob
import logging
import os
import site
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

from app.services import limits

log = logging.getLogger(__name__)

T = TypeVar("T")
R = TypeVar("R")

_nvidia_libs_loaded = False
_fraction: float | None = None  # the share of the GPU's memory torch was last allowed


def _preload_nvidia_libs() -> None:
    """Preload NVIDIA pip-installed shared libraries (cuDNN, NCCL, etc.) so
    ``torch.nn.functional.conv2d`` finds every cuDNN sub-library at runtime.

    The ``nvidia-cudnn-cu*`` pip package installs ``.so`` files into
    ``site-packages/nvidia/cudnn/lib/`` which is **not** on
    ``LD_LIBRARY_PATH`` by default, causing
    ``CUDNN_STATUS_SUBLIBRARY_VERSION_MISMATCH`` the first time cuDNN is
    invoked.
    """
    global _nvidia_libs_loaded
    if _nvidia_libs_loaded:
        return
    _nvidia_libs_loaded = True
    try:
        for sp in site.getsitepackages():
            for libdir in sorted(glob.glob(f"{sp}/nvidia/*/lib")):
                for so in sorted(glob.glob(f"{libdir}/*.so*")):
                    if "nvblas" in so:
                        # it takes the place of the processor's own matrix functions, and they then
                        # return nothing but zeros, or end the program: nobody here asks for that
                        continue
                    try:
                        ctypes.CDLL(so, mode=ctypes.RTLD_GLOBAL)
                    except OSError:
                        pass
        log.debug("NVIDIA pip-package libs preloaded")
    except Exception:
        log.debug("NVIDIA pip-package lib preload skipped", exc_info=True)


def cuda_torch():
    """torch with a usable CUDA device, or None. torch then refuses this process
    more of the GPU's memory than the limit (limits.py): also on Windows, whose
    driver would otherwise move what does not fit into the RAM."""
    global _fraction
    _preload_nvidia_libs()
    try:
        import torch
    except ImportError:
        return None
    if not torch.cuda.is_available():
        return None
    fraction = limits.get().gpu_percent / 100
    if fraction != _fraction:
        torch.cuda.set_per_process_memory_fraction(fraction)
        _fraction = fraction
    return torch


def headroom_bytes(total: int) -> int:
    """GPU memory to leave free, for other programs (Ask AI's model, the
    desktop, a browser showing the 3D view): what the limit leaves of `total`."""
    return total * (100 - limits.get().gpu_percent) // 100


def gpu_can_hold(nbytes: int) -> bool:
    """`nbytes` more fit on the GPU without passing the limit, counting what other programs use."""
    torch = cuda_torch()
    if torch is None:
        return False
    free, total = torch.cuda.mem_get_info()
    return free >= nbytes + headroom_bytes(total)


def release_gpu_memory() -> None:
    """Returns cached blocks to the driver so Ollama / training can use them."""
    torch = cuda_torch()
    if torch is not None:
        torch.cuda.empty_cache()


def default_workers() -> int:
    # keep a couple of cores for the API and the GPU feeder thread
    return max(2, min(16, (os.cpu_count() or 4) - 2))


def prefetch(items: Iterable[T], fn: Callable[[T], R], workers: int | None = None,
             ahead: int | None = None) -> Iterator[tuple[T, R]]:
    """Yields (item, fn(item)) in input order while fn runs on a thread pool,
    with at most `ahead` results in flight so a 1,000-frame survey is never
    held in memory at once. Exceptions raised by fn propagate at that item."""
    workers = workers or default_workers()
    ahead = ahead or workers * 2
    it = iter(items)
    with ThreadPoolExecutor(workers, thread_name_prefix="agrotwin-io") as ex:
        pending: deque = deque()

        def submit_next() -> None:
            for item in it:
                pending.append((item, ex.submit(fn, item)))
                return

        for _ in range(ahead):
            submit_next()
        while pending:
            item, fut = pending.popleft()
            submit_next()
            yield item, fut.result()
