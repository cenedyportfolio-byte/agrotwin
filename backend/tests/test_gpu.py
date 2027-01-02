"""The libraries the GPU needs (gpu): loading them must not change how the
processor calculates. One of them, NVBLAS, takes the place of the processor's
matrix functions; PyTorch then got nothing but zeros from them, or crashed.

Run (from backend/):  python -m tests.test_gpu
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from app.services import gpu  # noqa: E402


def main():
    gpu._preload_nvidia_libs()
    loaded = Path("/proc/self/maps")
    assert not loaded.exists() or "nvblas" not in loaded.read_text()
    a = np.random.default_rng(0).normal(size=(300, 200))
    right = np.einsum("ij,kj->ik", a, a)
    assert np.allclose(a @ a.T, right)
    try:
        import torch
    except ImportError:
        print("gpu: all checks passed (no PyTorch here)")
        return
    b = torch.from_numpy(a)
    assert np.allclose((b @ b.T).numpy(), right) and np.allclose(torch.cdist(b, b).diagonal().numpy(), 0, atol=1e-5)
    print("gpu: all checks passed")


if __name__ == "__main__":
    main()
