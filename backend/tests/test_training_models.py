"""The AI model files of Training OP (training_models), with a web server on
this computer in the place of the real ones:
- nothing is fetched unless it is asked for
- a file arrives whole, also when the connection breaks, or the server can't go on from the middle
- only the expected file is used; a wrong or damaged one is refused
- a download can be stopped, and goes on later where it stopped
- a file can be copied into the folder by hand, and SAM 3's must be
- what is said when a package is missing or too old

Run (from backend/):  python -m tests.test_training_models
"""

import dataclasses
import hashlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.training_field import raises  # first: it sets AgroTwin's folder

from app.services import training_models as m  # noqa: E402

FILE = bytes(range(256)) * 12_000  # 3 MB
asked: list[tuple[str, str | None, str]] = []  # path, Range, the name the program gave
slow = threading.Event()


class Site(BaseHTTPRequestHandler):
    """/whole /once-broken /no-range /other /gone /ill /slow, and /moved, as GitHub does it."""

    def log_message(self, *_):
        pass

    def do_GET(self):
        part = self.headers.get("Range")
        asked.append((self.path, part, self.headers.get("User-Agent", "")))
        before = [a for a in asked if a[0] == self.path]
        if self.path in ("/gone", "/ill"):
            return self.send_error(404 if self.path == "/gone" else 503)
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", "/whole")
            return self.end_headers()
        data = FILE[::-1] if self.path == "/other" else FILE
        begin = int(part[6:-1]) if part and self.path != "/no-range" else 0
        self.send_response(206 if begin else 200)
        self.send_header("Content-Length", str(len(data) - begin))
        self.end_headers()
        data = data[begin:]
        if self.path in ("/once-broken", "/no-range") and len(before) == 1:
            data = data[:1_000_000]  # and then the line goes dead
        if self.path == "/slow" and len(before) == 1:
            self.wfile.write(data[:1_000_000])
            slow.wait(10)
            return
        self.wfile.write(data)


def offer(model_id: str, path: str) -> None:
    """From now on this model is the test file, at this address."""
    m.CATALOGUE[model_id] = dataclasses.replace(
        m.CATALOGUE[model_id], url=f"http://127.0.0.1:{site.server_address[1]}{path}", size=len(FILE),
        sha256=hashlib.sha256(FILE).hexdigest())


def state(model_id: str) -> dict:
    return next(x for x in m.listing() if x["id"] == model_id)


def fetch(model_id: str, path: str) -> dict:
    offer(model_id, path)
    m.download(model_id)
    m.wait(model_id, 20)
    return state(model_id)


def test_catalogue():
    for model in m.CATALOGUE.values():
        assert model.licence and model.credit and model.use in ("enhance", "label", "words", "train", "program")
        if model.needs == "ollama":
            assert ":" in model.file and not model.sha256 and not model.steps
        elif model.steps:  # a person gets it
            assert not model.sha256 and model.url.startswith("https://")
        else:
            assert model.url.startswith("https://github.com/") and model.url.endswith(model.file) and len(model.sha256) == 64
            assert model.size > 1_000_000
    assert {x["state"] for x in m.listing()} == {"missing"} and not any(m.ready(i) for i in m.CATALOGUE)


def test_by_hand():
    """SAM 3: where to put the file is said, and it is taken as it is."""
    asked.clear()
    now = state("sam3")
    assert len(now["steps"]) == 4 and now["folder"] == str(m.folder()) and now["url"] == m.SAM3_PAGE
    assert "says how you get it" in raises(m.TrainingProblem, m.need, "sam3")
    assert "can't download SAM 3" in raises(m.TrainingProblem, m.download, "sam3") and state("sam3")["state"] == "missing"
    m.CATALOGUE["sam3"] = dataclasses.replace(m.CATALOGUE["sam3"], size=len(FILE))
    path = m.folder() / "sam3.pt"
    path.write_bytes(FILE[:1000])  # still being copied
    assert state("sam3")["state"] == "damaged" and not m.ready("sam3")
    path.write_bytes(FILE + b"newer")
    assert m.ready("sam3") and m.need("sam3") == path and not asked
    m.delete("sam3")
    assert state("sam3")["state"] == "missing"


def test_unasked():
    """Looking, and wanting to use one, fetches nothing."""
    offer("sam", "/whole")
    m.listing()
    assert not m.ready("sam")
    assert "Download it on the page" in raises(m.TrainingProblem, m.need, "sam")
    time.sleep(0.1)
    assert not asked and not list(m.folder().iterdir())


def test_whole():
    done = fetch("sam", "/moved")
    assert (done["state"], done["error"]) == ("ready", None) and m.ready("sam")
    assert m.need("sam").read_bytes() == FILE and [p.name for p in m.folder().iterdir()] == ["sam2.1_s.pt"]
    assert [a[0] for a in asked] == ["/moved", "/whole"]
    assert not any("agrotwin" in name.lower() for _, _, name in asked)  # the makers' site is not told who asks


def test_broken():
    asked.clear()
    assert fetch("yoloe", "/once-broken")["state"] == "ready"
    assert [a[1] for a in asked] == ["bytes=0-", "bytes=1000000-"] and m.need("yoloe").read_bytes() == FILE
    asked.clear()
    assert fetch("yolo", "/no-range")["state"] == "ready"  # it sends all of it again
    assert len(asked) == 2 and m.need("yolo").read_bytes() == FILE


def test_refused():
    asked.clear()
    wrong = fetch("localsr", "/other")
    assert wrong["state"] == "missing" and "not the expected one" in wrong["error"] and not m.ready("localsr")
    assert len(asked) == 1 and not list(m.folder().glob("4xLocal*"))
    asked.clear()
    gone = fetch("localsr", "/gone")
    assert gone["state"] == "missing" and "Not Found" in gone["error"] and len(asked) == 1  # asking again is of no use
    asked.clear()
    ill = fetch("localsr", "/ill")
    assert "could not be downloaded" in ill["error"] and len(asked) == m.TRIES  # this may pass
    m.CATALOGUE["localsr"] = dataclasses.replace(m.CATALOGUE["localsr"], size=10**16)
    m.download("localsr")
    m.wait("localsr")
    assert "not enough room" in state("localsr")["error"]


def test_stopped():
    asked.clear()
    offer("realesrgan", "/slow")
    m.download("realesrgan")
    m.download("realesrgan")  # pressed twice
    while state("realesrgan")["received_bytes"] < 1_000_000:  # what has come is counted at once
        time.sleep(0.01)
    assert state("realesrgan")["state"] == "downloading"
    m.cancel("realesrgan")
    slow.set()
    m.wait("realesrgan", 20)
    now = state("realesrgan")
    assert (now["state"], now["error"], now["received_bytes"]) == ("missing", None, 0) and len(asked) == 1
    assert fetch("realesrgan", "/slow")["state"] == "ready" and asked[1][1] == "bytes=1000000-"
    assert m.need("realesrgan").read_bytes() == FILE


def test_damaged():
    path = m.need("sam")
    path.write_bytes(FILE[::-1])  # the right size
    assert "damaged" in raises(m.TrainingProblem, m.need, "sam") and state("sam")["state"] == "damaged"
    path.write_bytes(FILE[:-1])
    assert state("sam")["state"] == "damaged" and not m.ready("sam")
    m.delete("sam")
    assert state("sam")["state"] == "missing" and not path.exists()
    path.write_bytes(FILE)  # copied in by hand
    assert m.need("sam") == path and state("sam")["state"] == "ready"


def test_packages():
    real = m.util.find_spec, m.metadata.version

    def missing(_):
        raise m.metadata.PackageNotFoundError

    try:
        for version, says in ((lambda _: "8.4.0", None), (lambda _: "9.0.1", None), (lambda _: "8.3.221", "too old (8.3.221)"), (missing, "Ultralytics")):
            m.metadata.version = version
            problem = m.package_problem("ultralytics")
            assert problem is None if says is None else says in problem and "setup once more" in problem
            assert m.package_problem("torch") is None and m.ready("sam") == (says is None)
        m.util.find_spec = lambda _: None
        assert "PyTorch" in m.package_problem("torch") and "PyTorch" in raises(m.TrainingProblem, m.need, "sam")
    finally:
        m.util.find_spec, m.metadata.version = real


def main():
    test_catalogue()
    test_unasked()
    test_whole()
    test_broken()
    test_refused()
    test_stopped()
    test_damaged()
    test_by_hand()
    test_packages()
    print("training models: all checks passed")


if __name__ == "__main__":
    site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    site.daemon_threads = True
    threading.Thread(target=site.serve_forever, daemon=True).start()
    m.PAUSE_S = 0.01
    main()
