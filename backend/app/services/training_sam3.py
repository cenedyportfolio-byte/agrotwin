"""SAM 3 of Meta, which finds and outlines everything a few words name, for
Training OP's typed search (training_typed). It runs in Ultralytics.

Ultralytics would install two more packages for it, `clip` and `timm`. Of these
it uses three small things, which are written here instead: the splitting of
words (clip_words), and two layers of its network.

The file with its weights (sam3.pt) is given by Meta to everybody in person, so
AgroTwin can't download it: training_models says how to get it. It holds only
numbers: no program code of it is run (torch.load with weights_only).
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

import numpy as np

from app.services import clip_words, training_models
from app.services.training_service import TrainingProblem

log = logging.getLogger(__name__)

KNOWN = 0.5  # the share of the network's weights that must come from the file
SAME = 0.5  # finds that share more than this are one
INPUT = 1008  # pixels: what it was made for; every picture is enlarged to that


@contextmanager
def _small_packages() -> Iterator[None]:
    """`clip` and `timm`, as far as Ultralytics uses them here, while the network is built."""
    from torch import nn
    from ultralytics.models.sam.sam3 import vitdet

    class Mlp(nn.Module):  # with the names its weights have in the file
        def __init__(self, in_features, hidden_features, act_layer=nn.GELU, drop=(0.0, 0.0)):
            super().__init__()
            self.fc1, self.act, self.drop1 = nn.Linear(in_features, hidden_features), act_layer(), nn.Dropout(drop[0])
            self.fc2, self.drop2 = nn.Linear(hidden_features, in_features), nn.Dropout(drop[1])

        def forward(self, x):
            return self.drop2(self.fc2(self.drop1(self.act(self.fc1(x)))))

    class DropPath(nn.Identity):  # leaves parts out while it is trained: never here
        pass

    clip, timm = ModuleType("clip"), ModuleType("timm")
    clip.simple_tokenizer, timm.layers = ModuleType("clip.simple_tokenizer"), ModuleType("timm.layers")
    clip.simple_tokenizer.SimpleTokenizer = clip_words.Splitter
    timm.layers.Mlp, timm.layers.DropPath = Mlp, DropPath
    mine = {"clip": clip, "timm": timm, "timm.layers": timm.layers}
    before = {name: sys.modules.get(name) for name in mine}
    asks, vitdet.check_requirements = vitdet.check_requirements, lambda *_, **__: True
    sys.modules.update(mine)
    try:
        yield
    finally:
        vitdet.check_requirements = asks
        for name, module in before.items():
            if module is None:
                del sys.modules[name]
            else:
                sys.modules[name] = module


class Sam3:
    """Ready to look for words. `device`: "cuda" or "cpu"."""

    def __init__(self, path: Path, device: str):
        from ultralytics.models.sam import SAM3SemanticPredictor

        self._predictor = SAM3SemanticPredictor(overrides=dict(
            conf=0.25, iou=SAME, agnostic_nms=True, imgsz=INPUT, task="segment", mode="predict", model=str(path), device=device,
            verbose=False, save=False, **({"quantize": 16} if device == "cuda" else {})))
        with _small_packages(), _counted() as loaded:
            try:
                self._predictor.setup_model(None, verbose=False)
            except (OSError, RuntimeError, ValueError, EOFError, LookupError, TypeError) as exc:
                if type(exc).__name__ == "OutOfMemoryError":
                    raise
                log.warning("training: %s: %s", path, exc)
                raise TrainingProblem(f"The file {path.name} can't be read: it is not complete, or something else. Copy it "
                                      "into the folder again.") from exc
        if loaded[0] < KNOWN:
            raise TrainingProblem(f"The file {path.name} does not hold SAM 3. Get it once more from {training_models.SAM3_PAGE}.")

    def find(self, picture: np.ndarray, words: list[str], lowest: float):
        """Ultralytics' result: boxes, masks and how sure it is of each, for finds surer than `lowest`."""
        self._predictor.args.conf = lowest
        self._predictor.reset_image()
        self._predictor.set_image(np.ascontiguousarray(picture))
        return self._predictor(text=words)[0]


@contextmanager
def _counted() -> Iterator[list[float]]:
    """Which share of the network's weights was in the file: Ultralytics is
    silent when they are others, and the network would find nothing."""
    from ultralytics.models.sam import build_sam3

    share, real = [0.0], build_sam3._load_checkpoint

    def load(model, checkpoint, interactive=False):
        put = model.load_state_dict

        def count(weights, strict=True):
            mine = model.state_dict()
            share[0] = sum(name in weights and weights[name].shape == w.shape for name, w in mine.items()) / max(len(mine), 1)
            return put(weights, strict=strict)

        model.load_state_dict = count
        try:
            return real(model, checkpoint, interactive)
        finally:
            del model.load_state_dict

    build_sam3._load_checkpoint = load
    try:
        yield share
    finally:
        build_sam3._load_checkpoint = real
