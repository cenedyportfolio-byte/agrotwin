"""Ollama, the program that runs AI models for text and pictures on this
computer (https://ollama.com). It is optional. Ask AI (llm_service) lets it
write the answers; Training OP asks a model that can look at pictures for what
somebody typed (training_typed).

Its server is the one in the settings, else one on the two usual ports. The
models are kept by Ollama itself, in its own folder.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException

from app.config import settings

log = logging.getLogger(__name__)

PAGE = "https://ollama.com/download"
USUAL = ("http://127.0.0.1:11435", "http://127.0.0.1:11434")
ANSWERS_WITHIN_S = 3.0  # one that is there soon says which models it has
KNOWN_FOR_S = 3.0
LONGEST_S = 600.0  # without a word: a large model is read from a slow disk, or runs on the processor

_lock = threading.Lock()
_known: tuple[float, dict[str, dict[str, int]]] = (-KNOWN_FOR_S, {})


class OllamaProblem(Exception):
    """It can't be reached, or says why it can't do this."""


def servers() -> dict[str, dict[str, int]]:
    """Those that answer, each with its models and their bytes."""
    global _known
    with _lock:
        if time.monotonic() - _known[0] < KNOWN_FOR_S:
            return _known[1]
        asked = list(dict.fromkeys((settings.ollama_base_url.rstrip("/"), *USUAL)))
        with ThreadPoolExecutor(len(asked)) as pool:  # on Windows a port without a server takes its time to say so
            found = {server: models for server, models in zip(asked, pool.map(_models, asked)) if models is not None}
        _known = time.monotonic(), found
        return found


def _models(server: str) -> dict[str, int] | None:
    try:
        with _ask(server, "/api/tags") as answer:
            return {m["name"]: int(m.get("size") or 0) for m in json.load(answer).get("models") or []}
    except (OllamaProblem, ValueError, LookupError, TypeError, AttributeError, OSError):
        return None


def server_of(model: str) -> str | None:
    """The server that has this model."""
    return next((server for server, models in servers().items() if model in models), None)


def _look_again() -> None:
    global _known
    _known = -KNOWN_FOR_S, {}


def _ask(server: str, path: str, body: dict | None = None, method: str | None = None, timeout: float = ANSWERS_WITHIN_S):
    data = None if body is None else json.dumps(body).encode()
    try:
        return urllib.request.urlopen(urllib.request.Request(
            server + path, data, {"Content-Type": "application/json"}, method=method), timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            said = json.load(exc)["error"]
        except (ValueError, LookupError, TypeError, OSError):
            said = f"{exc.code} {exc.reason}"
        raise OllamaProblem(said) from exc
    except (OSError, HTTPException) as exc:
        raise OllamaProblem(f"no answer from {server} ({getattr(exc, 'reason', None) or exc})") from exc


def _lines(answer) -> Iterable[dict]:
    """What it says bit by bit, one JSON object a line."""
    try:
        for line in answer:
            said = json.loads(line)
            if said.get("error"):
                raise OllamaProblem(said["error"])
            yield said
    except (OSError, HTTPException, ValueError) as exc:
        raise OllamaProblem(f"the connection broke off ({exc})") from exc


def pull(model: str, tell: Callable[[int], None], stopped: Callable[[], bool]) -> None:
    """Lets Ollama download the model. `tell` hears how many bytes have come.
    What has come when it is stopped is used the next time."""
    server = next(iter(servers()), None)
    if server is None:
        raise OllamaProblem("it does not run on this computer")
    parts: dict[str, int] = {}
    with _ask(server, "/api/pull", {"model": model}, timeout=LONGEST_S) as answer:
        for said in _lines(answer):
            if stopped():
                return
            if said.get("digest"):
                parts[said["digest"]] = said.get("completed") or 0
                tell(sum(parts.values()))
    _look_again()


def delete(model: str) -> None:
    server = server_of(model)
    if server:
        _ask(server, "/api/delete", {"model": model}, "DELETE", timeout=30).close()
    _look_again()


def is_loaded(model: str) -> bool:
    server = server_of(model)
    if server is None:
        return False
    try:
        with _ask(server, "/api/ps") as answer:
            return any(m.get("name") == model for m in json.load(answer).get("models") or [])
    except (OllamaProblem, ValueError, OSError):
        return False


def unload(model: str) -> None:
    """Takes the model out of the GPU's memory at once; Ollama itself would wait some minutes."""
    server = server_of(model)
    if server:
        try:
            _ask(server, "/api/generate", {"model": model, "keep_alive": 0}, timeout=20).close()
        except OllamaProblem as exc:
            log.warning("ollama: %s stays loaded: %s", model, exc)


def look(model: str, question: str, picture: bytes, form: dict, longest: int = 1500, room: int = 4096,
         check: Callable[[], None] = lambda: None, enough: Callable[[str], bool] = lambda text: False,
         ) -> tuple[str, list[tuple[str, float]]]:
    """What the model answers to a question about a picture (JPEG, PNG), as JSON of
    this `form` (a JSON schema), and how sure it was of each piece of the answer
    (0 to 1; [] when this Ollama doesn't say). `longest`: pieces of the answer;
    `room`: of everything together. `check` is called meanwhile; what it raises
    ends it. `enough` hears the answer so far: with True it ends there."""
    server = server_of(model)
    if server is None:
        raise OllamaProblem(f"it has no model {model}")
    text, sure = "", []
    with _ask(server, "/api/chat", {
            "model": model, "stream": True, "think": False, "format": form, "logprobs": True,
            "messages": [{"role": "user", "content": question, "images": [base64.b64encode(picture).decode()]}],
            # no penalty for repeating: numbers are made of the same few pieces again and again
            "options": {"temperature": 0, "seed": 1, "repeat_penalty": 1.0, "num_ctx": room, "num_predict": longest}},
            timeout=LONGEST_S) as answer:
        for said in _lines(answer):
            check()
            text += (said.get("message") or {}).get("content") or ""
            sure += [(piece["token"], math.exp(piece["logprob"])) for piece in said.get("logprobs") or []]
            if enough(text):
                break
    return text, sure
