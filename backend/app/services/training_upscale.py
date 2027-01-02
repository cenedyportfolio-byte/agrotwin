"""Makes a picture 2 or 4 times larger, for Training OP (training_enhance).

    with Enlarger("localsr", 4) as enlarge:
        large = enlarge(picture)          # a colour photo: (height, width, 3) of 0-255, both times
        large = enlarge.values(ndvi, 0.1, 0.9)   # measurements: (height, width)

- "localsr" and "realesrgan" are networks that were trained on photographs:
  they draw what a sharper photo would most likely show. LocalSR stays close to
  the original; Real-ESRGAN also paints textures of its own.
- "bicubic" is the ordinary way: it adds nothing, and needs no model.

Both networks make a picture 4 times larger; for 2 times that is halved again.
A large picture goes through in pieces with as much of their surroundings as
the network looks at, so nothing shows where they meet. The pieces are as large
as the GPU has room for. Without a GPU, LocalSR runs on the processor.

Bands and vegetation indices hold measurements, which a network that paints
would falsify. `values` lets it say only how a pixel's value is spread over the
smaller pixels made from it: their mean is what was measured.
"""

from __future__ import annotations

import json
import logging
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.services import gpu, training_jobs, training_models
from app.services.training_service import TrainingProblem

log = logging.getLogger(__name__)

SCALES = (2, 4)
NATIVE = 4  # how much larger the networks make a picture
SMALLEST_PX = 128  # the side of a piece
CORRECTIONS = 4  # of what a network made of measurements, before the last one


@dataclass(frozen=True)
class Method:
    name: str  # in the names of the sets
    title: str  # for people
    model: str | None  # in training_models.CATALOGUE
    around: int  # pixels around a piece that change what it becomes
    bytes_per_pixel: int  # GPU memory for a piece, for each of its pixels
    largest_px: int  # the side of a piece
    needs_gpu: bool = False
    paints: bool = False  # details that were not in the photo: never on measurements


METHODS = {
    "localsr": Method("LocalSR", "LocalSR (AI)", "localsr", 32, 1400, 1152),
    "realesrgan": Method("RealESRGAN", "Real-ESRGAN (AI)", "realesrgan", 64, 11_500, 512, needs_gpu=True, paints=True),
    "bicubic": Method("Bicubic", "Normal enlarging", None, 4, 0, 4096),
}


def enlarge_plainly(picture: np.ndarray, scale: int) -> np.ndarray:
    import cv2

    height, width = picture.shape[:2]
    return cv2.resize(picture, (width * scale, height * scale), interpolation=cv2.INTER_CUBIC)


class Enlarger:
    """Holds the network while pictures go through it, and frees the GPU after.
    `on_gpu` False: the processor does the work."""

    def __init__(self, method: str, scale: int, on_gpu: bool = True):
        if method not in METHODS or scale not in SCALES:
            raise TrainingProblem("There is no such way to enlarge.")
        self.method, self.scale = METHODS[method], scale
        self._id, self._network, self._torch = method, None, None
        self._piece, self._on_gpu = self.method.largest_px, on_gpu

    def __enter__(self) -> Enlarger:
        if self.method.model:
            path = training_models.need(self.method.model)
            torch = gpu.cuda_torch() if self._on_gpu else None
            self._on_gpu = torch is not None
            if torch is None:
                if self.method.needs_gpu:
                    raise TrainingProblem(f"{self.method.title} needs an NVIDIA graphics card. Use LocalSR here.")
                import torch
            self._torch = torch
            network = (_pulse if self._id == "localsr" else _rrdb)(path).eval().to(memory_format=torch.channels_last)
            self._network = network.half().cuda() if self._on_gpu else network
            self._piece = self._first_piece()
        return self

    def __exit__(self, *_) -> None:
        self._network = None
        if self._torch is not None:
            gpu.release_gpu_memory()

    @property
    def around(self) -> int:
        """How many pixels around a picture change what it becomes."""
        return self.method.around

    def __call__(self, picture: np.ndarray, around: int = 0) -> np.ndarray:
        """`picture`, larger. With `around`, its outer pixels are only its
        surroundings: they are looked at, and left out of the result."""
        import cv2

        if self._network is None:
            large, native = enlarge_plainly(picture, self.scale), self.scale
        else:
            large, native = self._through(picture), NATIVE
        large = _inner(large, around * native)
        if native != self.scale:
            size = large.shape[1] * self.scale // native, large.shape[0] * self.scale // native
            large = cv2.resize(large, size, interpolation=cv2.INTER_AREA)
        return large

    def values(self, measured: np.ndarray, low: float, high: float, around: int = 0) -> np.ndarray:
        """Measurements (height, width), larger. What is made of a pixel has the
        pixel's value as its mean. `low`, `high`: about the lowest and the
        highest value of the whole map, which the network gets as black and white."""
        import cv2

        measured, low, high = measured.astype(np.float32), float(low), float(high)
        span = max(high - low, 1e-9) * 1.3  # room for the few values beyond them
        grey = np.clip((measured - (low + high) / 2) / span + 0.5, 0, 1)
        large = self(grey)
        large = (large - 0.5) * span + (low + high) / 2
        size = large.shape[::-1]
        for i in range(CORRECTIONS + 1):  # smoothly, and what is still missing then evenly
            off = measured - cv2.resize(large, measured.shape[::-1], interpolation=cv2.INTER_AREA)
            large += cv2.resize(off, size, interpolation=cv2.INTER_LINEAR if i < CORRECTIONS else cv2.INTER_NEAREST)
        return _inner(large, around * self.scale)

    # ── through the network ──

    def _first_piece(self) -> int:
        """As large as fits into the GPU memory that is free now."""
        if not self._on_gpu:
            return 256
        room = training_jobs.gpu_room(for_long=True) * 0.8
        side = int((room / self.method.bytes_per_pixel) ** 0.5) - 2 * self.around
        return max(SMALLEST_PX, min(self.method.largest_px, side // 32 * 32))

    def _through(self, picture: np.ndarray) -> np.ndarray:
        while True:
            try:
                return self._pieces(picture, self._piece)
            except self._torch.cuda.OutOfMemoryError:
                self._torch.cuda.empty_cache()
                if self._piece <= SMALLEST_PX:
                    raise TrainingProblem("The graphics card has no memory left for this. Close other programs that use "
                                          "it (Ask AI, games, the 3D view), then start again.") from None
                self._piece = max(SMALLEST_PX, self._piece // 2)
                log.info("training: pieces of %d px now, the GPU's memory is short", self._piece)

    def _pieces(self, picture: np.ndarray, side: int) -> np.ndarray:
        """`picture`: colours of 0-255, or one grey (height, width) of 0-1."""
        torch, around = self._torch, self.around
        height, width = picture.shape[:2]
        grey = picture.ndim == 2
        out = np.empty((height * NATIVE, width * NATIVE), np.float32) if grey else np.empty(
            (height * NATIVE, width * NATIVE, 3), np.uint8)
        whole = torch.from_numpy(np.ascontiguousarray(picture))
        whole = whole.expand(3, -1, -1) if grey else whole.permute(2, 0, 1)
        with torch.inference_mode():
            for y, y1 in _parts(height, side):
                for x, x1 in _parts(width, side):
                    a, b, c, d = max(0, y - around), min(height, y1 + around), max(0, x - around), min(width, x1 + around)
                    piece = whole[None, :, a:b, c:d]
                    piece = (piece.cuda().half() if self._on_gpu else piece.float()) / (1 if grey else 255)
                    piece = piece.to(memory_format=torch.channels_last)  # a quarter faster
                    large = self._network(piece)[0].float()
                    large = large[:, (y - a) * NATIVE:(y1 - a) * NATIVE, (x - c) * NATIVE:(x1 - c) * NATIVE]
                    large = large.mean(0) if grey else (large.clamp(0, 1) * 255).round().byte().permute(1, 2, 0)
                    out[y * NATIVE:y1 * NATIVE, x * NATIVE:x1 * NATIVE] = large.cpu().numpy()
        return out


def _inner(picture: np.ndarray, edge: int) -> np.ndarray:
    return picture[edge:picture.shape[0] - edge, edge:picture.shape[1] - edge]


def _parts(length: int, longest: int) -> list[tuple[int, int]]:
    """Where equal parts of it, none longer than `longest`, begin and end."""
    count = -(-length // longest)
    ends = [round(i * length / count) for i in range(count + 1)]
    return list(zip(ends, ends[1:]))


# ---------------------------------------------------------------------------
# the networks
# ---------------------------------------------------------------------------


def _pulse(path: Path):
    from app.services.training_pulse import PULSE

    weights = _safetensors(path)
    blocks = {name.split(".")[1] for name in weights if name.startswith("body.")}
    network = PULSE(weights["stem.weight"].shape[0], scale=NATIVE, n_blocks=len(blocks))
    network.load_state_dict(weights)
    return network


def _safetensors(path: Path) -> dict:
    """The weights in a .safetensors file: the length of a JSON header (8
    bytes), the header (each one's type, shape and place), the numbers."""
    import torch

    raw = path.read_bytes()
    (length,) = struct.unpack("<Q", raw[:8])
    types = {"F32": np.float32, "F16": np.float16}
    out = {}
    for name, about in json.loads(raw[8:8 + length]).items():
        if name != "__metadata__":
            begin, end = (8 + length + n for n in about["data_offsets"])
            out[name] = torch.from_numpy(np.frombuffer(raw[begin:end], types[about["dtype"]]).reshape(about["shape"]).copy())
    return out


def _rrdb(path: Path):
    """Real-ESRGAN's network (RRDBNet: 23 blocks, 64 channels), by the names its weights have."""
    import torch
    from torch import nn
    from torch.nn import functional as F

    class Dense(nn.Module):
        def __init__(self):
            super().__init__()
            for i in range(5):
                setattr(self, f"conv{i + 1}", nn.Conv2d(64 + i * 32, 32 if i < 4 else 64, 3, padding=1))

        def forward(self, x):
            seen = [x]
            for i in range(1, 5):
                seen.append(F.leaky_relu(getattr(self, f"conv{i}")(torch.cat(seen, 1)), 0.2))
            return self.conv5(torch.cat(seen, 1)) * 0.2 + x

    class Block(nn.Module):
        def __init__(self):
            super().__init__()
            self.rdb1, self.rdb2, self.rdb3 = Dense(), Dense(), Dense()

        def forward(self, x):
            return self.rdb3(self.rdb2(self.rdb1(x))) * 0.2 + x

    class Network(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv_first = nn.Conv2d(3, 64, 3, padding=1)
            self.body = nn.Sequential(*(Block() for _ in range(23)))
            for name in ("conv_body", "conv_up1", "conv_up2", "conv_hr"):
                setattr(self, name, nn.Conv2d(64, 64, 3, padding=1))
            self.conv_last = nn.Conv2d(64, 3, 3, padding=1)

        def forward(self, x):
            x = self.conv_first(x)
            x = x + self.conv_body(self.body(x))
            for conv in (self.conv_up1, self.conv_up2):
                x = F.leaky_relu(conv(F.interpolate(x, scale_factor=2)), 0.2)
            return self.conv_last(F.leaky_relu(self.conv_hr(x), 0.2))

    network = Network()
    network.load_state_dict(torch.load(path, map_location="cpu", weights_only=True)["params_ema"])
    return network
