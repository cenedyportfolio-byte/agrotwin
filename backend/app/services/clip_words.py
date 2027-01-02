"""Splits English words into the pieces CLIP was trained with. The models of
Training OP that are told in words what to look for (training_typed) know each
piece by its number.

The list of pieces (app/assets/clip_words.txt.gz) and the way of splitting are
those of OpenAI's CLIP (https://github.com/openai/CLIP, MIT licence). Its
Python package, which Ultralytics would ask for, is not needed.
"""

from __future__ import annotations

import gzip
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

import numpy as np

LIST = Path(__file__).resolve().parent.parent / "assets" / "clip_words.txt.gz"
JOINS = 48_894  # lines of the list that are used: each says which two pieces make a longer one
BEGIN, END = "<|startoftext|>", "<|endoftext|>"
LONGEST = 77  # pieces of a text CLIP reads
_WORD = re.compile(r"'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|(?:[^\s\w]|_)+", re.IGNORECASE)


@lru_cache(maxsize=1)
def _pieces() -> tuple[dict[str, int], dict[tuple[str, str], int], dict[int, str]]:
    """Each piece's number, the order in which two are joined, and the letter that stands for each byte."""
    plain = [*range(ord("!"), ord("~") + 1), *range(ord("¡"), ord("¬") + 1), *range(ord("®"), ord("ÿ") + 1)]
    others = [b for b in range(256) if b not in plain]
    letters = {**{b: chr(b) for b in plain}, **{b: chr(256 + i) for i, b in enumerate(others)}}
    with gzip.open(LIST, "rt", encoding="utf-8") as file:
        joins = [tuple(line.split()) for line in file.read().split("\n")[1:JOINS + 1]]
    pieces = [*letters.values(), *(f"{c}</w>" for c in letters.values()), *("".join(join) for join in joins), BEGIN, END]
    return {piece: i for i, piece in enumerate(pieces)}, {join: i for i, join in enumerate(joins)}, letters


@lru_cache(maxsize=1000)
def _split(word: str) -> tuple[str, ...]:
    """The word in the longest pieces there are, the commonest joined first."""
    _, order, letters = _pieces()
    now = [letters[b] for b in word.encode("utf-8")]
    now[-1] += "</w>"
    while len(now) > 1:
        pairs = set(zip(now, now[1:]))
        first = min(pairs, key=lambda pair: order.get(pair, len(order)))
        if first not in order:
            break
        joined, i = [], 0
        while i < len(now):
            if tuple(now[i:i + 2]) == first:
                joined.append(now[i] + now[i + 1])
                i += 2
            else:
                joined.append(now[i])
                i += 1
        now = joined
    return tuple(now)


def numbers(texts: Iterable[str], length: int = LONGEST) -> np.ndarray:
    """One row for each text: the numbers of its pieces between those for its
    beginning and its end, then zeros up to `length`. A longer one is cut off."""
    known, _, _ = _pieces()
    texts = list(texts)
    out = np.zeros((len(texts), length), np.int64)
    for row, text in zip(out, texts):
        mine = [known[piece] for word in _WORD.findall(" ".join(text.split()).lower()) for piece in _split(word)]
        mine = [known[BEGIN], *mine[:length - 2], known[END]]
        row[:len(mine)] = mine
    return out


class Splitter:
    """`numbers` as torch has it, in the form Ultralytics' SAM 3 calls it."""

    def __call__(self, texts: str | list[str], context_length: int = LONGEST):
        import torch

        return torch.from_numpy(numbers([texts] if isinstance(texts, str) else texts, context_length))
