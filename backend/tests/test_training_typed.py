"""Training OP's typed search (training_typed), with stand-ins for the AIs and
an Ollama server of its own on this computer:
- what somebody types is split into what is wanted and what is not
- SAM 3, YOLOE and the vision model each mark the test field's weeds, in the
  pictures' own pixels, whichever way each looks at them
- what is not wanted is left out, and the crop is not taken for a weed
- an answer that is cut off, doubled or nonsense does no harm
- finds get the chosen class, and wait for a person to check them
- while a flight's map is made, the vision model leaves the graphics card
- Ollama downloads and deletes the vision model

Run (from backend/):  python -m tests.test_training_typed
"""

import base64
import json
import re
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from tests.training_field import SIDE, cut, orthophoto, raises, weeds_in  # first: it sets AgroTwin's folder

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.services import clip_words, ollama, training_jobs, training_models  # noqa: E402
from app.services import training_ai as ai  # noqa: E402
from app.services import training_typed as typed  # noqa: E402
from app.services.training_service import TrainingProblem  # noqa: E402
from app.services.training_typed import Wish, asked_for, one  # noqa: E402
from tests.test_training_ai import Rows, dark_green, tensor  # noqa: E402

VLM = training_models.CATALOGUE["vlm"].file


# ---------------------------------------------------------------------------
# an Ollama that sees the dark green of the test field's weeds
# ---------------------------------------------------------------------------


class Ollama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    models: dict[str, int] = {"llama3.2:3b": 2_000_000_000}
    loaded: set[str] = set()
    asked: list[dict] = []
    answer = None  # instead of what it sees
    slowly = 0.0

    def log_message(self, *_):
        pass

    def _say(self, said: dict, code: int = 200):
        data = json.dumps(said).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _bit_by_bit(self, lines):
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for line in lines:
                data = json.dumps(line).encode() + b"\n"
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()
                time.sleep(self.slowly)
            self.wfile.write(b"0\r\n\r\n")
        except OSError:  # who asked has gone
            self.close_connection = True

    def _body(self) -> dict:
        return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

    def do_GET(self):
        self._say({"models": [{"name": m, "size": s} for m, s in self.models.items() if self.path == "/api/tags" or m in self.loaded]})

    def do_DELETE(self):
        self.models.pop(self._body()["model"])
        self._say({})

    def do_POST(self):
        body = self._body()
        if self.path == "/api/pull":
            if body["model"] not in (VLM, "broken"):
                return self._bit_by_bit([{"status": "pulling manifest"}, {"error": "pull model manifest: file does not exist"}])
            size = 900
            self._bit_by_bit([{"status": "pulling manifest"},
                              *({"status": "pulling a", "digest": "sha256:a", "total": size, "completed": done} for done in range(0, size + 1, 300)),
                              {"status": "pulling b", "digest": "sha256:b", "total": 100, "completed": 100}, {"status": "success"}])
            self.models[body["model"]] = 1000
        elif self.path == "/api/generate":
            assert body["keep_alive"] == 0
            self.loaded.discard(body["model"])
            self._say({"done": True})
        else:
            if body["model"] not in self.models:
                return self._say({"error": f"model '{body['model']}' not found"}, 404)
            self.loaded.add(body["model"])
            self.asked.append(body)
            picture = cv2.imdecode(np.frombuffer(base64.b64decode(body["messages"][0]["images"][0]), np.uint8), cv2.IMREAD_COLOR)
            text = self.answer if self.answer is not None else self._sees(picture)
            lines, held = [], ""
            for piece in re.findall(r"\d|[^\d\s]*\s+|[^\d\s]+", text):
                now = held + piece
                held = now[len(now.rstrip()):]  # Ollama sends spaces only together with what follows them
                lines.append({"message": {"content": now.rstrip()}, "done": False,
                              "logprobs": [{"token": piece, "logprob": -0.1 if piece.isdigit() else -3}]})
            self._bit_by_bit([*lines, {"message": {"content": ""}, "done": True}])

    @staticmethod
    def _sees(picture) -> str:
        high, wide = picture.shape[:2]
        count, _, stats, _ = cv2.connectedComponentsWithStats(cv2.medianBlur(dark_green(picture), 9))
        return json.dumps([{"bbox_2d": [round(x / wide * 1000), round(y / high * 1000), round((x + w) / wide * 1000), round((y + h) / high * 1000)],
                            "label": "weed"} for x, y, w, h, size in stats[1:count] if size > 250])


@contextmanager
def with_ollama():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    before, ollama.USUAL = ollama.USUAL, (f"http://127.0.0.1:{server.server_address[1]}",)
    ollama._look_again()
    try:
        yield
    finally:
        ollama.USUAL = before
        ollama._look_again()
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# the other two
# ---------------------------------------------------------------------------


class Sees:
    """In the place of SAM 3 and of YOLOE: finds the weeds by their dark green
    when it is asked for weeds, and the crop's plants when it is asked for soybeans."""

    def __init__(self):
        self.shown: list[tuple[int, int]] = []
        self.things: list[str] = []
        self.times = 0  # it was told of them
        self.model = SimpleNamespace(model=[Head()])

    def find(self, picture, things, lowest):
        self.shown.append(picture.shape[:2])
        boxes, sure, kind, masks = [], [], [], []
        for i, thing in enumerate(things):
            mask = dark_green(picture) if "weed" in thing else light_green(picture)
            count, parts, stats, _ = cv2.connectedComponentsWithStats(cv2.medianBlur(mask, 5))
            for j in range(1, count):
                x, y, w, h, size = stats[j]
                if size > 60 and 0.8 >= lowest:
                    boxes.append((x, y, x + w, y + h))
                    sure.append(0.8)
                    kind.append(float(i))
                    masks.append(parts == j)
        there = bool(boxes)
        return SimpleNamespace(boxes=Rows(tensor(boxes), tensor(sure), tensor(kind)) if there else None,
                               masks=SimpleNamespace(data=tensor(np.array(masks))) if there else None)

    def set_classes(self, things, meaning):
        assert meaning.shape == (1, len(things), 4)
        self.things, self.times = things, self.times + 1

    def predict(self, picture, conf, **_):
        return [self.find(picture, self.things, conf)]


class Head:
    def parameters(self):
        import torch

        yield torch.zeros(1)

    def get_tpe(self, meaning):
        return meaning


def light_green(picture: np.ndarray) -> np.ndarray:
    b, g, r = (picture[..., i].astype(int) for i in range(3))
    return ((g > 1.15 * r) & (g > 1.15 * b) & (g >= 125)).astype(np.uint8)


@contextmanager
def with_models(**these):
    """These are loaded, and everything they need is there."""
    real = ai._model, training_models.need, training_models.ready

    @contextmanager
    def model(key, _kind, _load):
        yield these[key]

    ai._model, training_models.need, training_models.ready = model, lambda *_: None, lambda *_: False
    try:
        yield
    finally:
        ai._model, training_models.need, training_models.ready = real


# ---------------------------------------------------------------------------
# the checks
# ---------------------------------------------------------------------------


def test_sentences():
    for text, wanted, unwanted in (
            ("weeds", ["weeds"], []), ("Find Weeds.", ["Weeds"], []), ("find all the weeds in this image", ["weeds"], []),
            ("please show me where the weeds are", ["weeds"], []), ("weeds but not soybeans", ["weeds"], ["soybeans"]),
            ("find all weeds and grass, not the soybeans", ["weeds", "grass"], ["soybeans"]),
            ("find the plants that are not soybeans or maize", ["plants"], ["soybeans", "maize"]),
            ("find weeds. Ignore the crop.", ["weeds"], ["crop"]), ("weeds in soybean", ["weeds"], []),
            ("I want to see tall grass between the rows", ["tall grass"], []), ("“palmer amaranth”", ["palmer amaranth"], []),
            ("weeds, Weeds and weeds", ["weeds"], []), ("weeds, not weeds", ["weeds"], []),
            ("Andes grass; notched leaves", ["Andes grass", "notched leaves"], []), ("find the", [], []), ("?!", [], [])):
        assert asked_for(text) == (wanted, unwanted), (text, asked_for(text))
    assert len(asked_for(",".join(f"plant {i}" for i in range(50)))[0]) == typed.MOST_WORDS
    assert [one(t) for t in ("weeds", "grasses", "grass", "thistles", "bushes", "leaves", "cactus", "peas", "Gas")] == \
        ["weed", "grass", "grass", "thistle", "bush", "leaf", "cactus", "pea", "gas"]
    assert typed._with_crop(["weeds"], [], "soybean") == (["weeds"], ["soybean"])
    assert typed._with_crop(["weeds"], ["crops"], "soybean") == (["weeds"], ["soybean"])
    assert typed._with_crop(["weeds"], ["soybean plants"], "soybean") == (["weeds"], ["soybean plants"])
    assert typed._with_crop(["weeds", "soybeans"], [], "soybean")[1] == [] == typed._with_crop(["grass"], [], "soybean")[1]
    assert typed._with_crop(["weeds"], [], None) == (["weeds"], [])


def test_refused(project):
    for wish, says in ((Wish("  ", "words"), "Type what"), (Wish("x" * 301, "words"), "too long"), (Wish("weeds", "gpt"), "Choose the AI"),
                       (Wish("আগাছা খুঁজে বের করো", "words"), "only English"), (Wish("find all the", "sam3"), "Say what to look for"),
                       (Wish("weeds", "sam3"), "“AI models” says how you get it"), (Wish("weeds", "words"), "Download it on the page"),
                       (Wish("weeds", "vlm"), "needs Ollama")):
        assert says in raises(TrainingProblem, typed.check, wish), says
        assert says in raises(TrainingProblem, ai.check_finder, project, "typed", None, wish)
    with with_ollama():
        assert "not on this computer yet" in raises(TrainingProblem, typed.check, Wish("weeds", "vlm"))
    with with_models():
        assert "no class thistle" in raises(TrainingProblem, ai.finder, project, "typed", None, Wish("weeds", "words", "thistle"))


def right(project, wish: Wish, near: float = 5):
    """The AI marks every weed of each picture once, where it is, and nothing else."""
    look = ai.finder(project, "typed", None, wish)
    for name in ("m_r001_c001", "m_r002_c003", "m_r003_c002"):
        picture = next(p for p in project.pictures if p.name.endswith(name[1:]))
        found = ai.find(project, picture.name, look, 0.35)
        weeds = weeds_in(picture)
        assert len(found) == len(weeds) > 0, (wish, picture.name, len(found), len(weeds))
        for weed in weeds:
            a, b, c, d = weed.box
            assert any(np.abs(np.array(f.box) - (a, b, c, d)).max() < near for f in found), (wish, weed.box, [f.box for f in found])
        assert all(f.ai and f.label == (wish.label or "weed") and 0.35 <= f.score <= 1 for f in found)
    return found


def test_sam3_and_yoloe(project):
    sam3, yoloe = Sees(), Sees()
    real, told = typed._meaning, []

    def meaning(names):
        told.append(names)
        return __import__("torch").zeros(1, len(names), 4)

    typed._meaning = meaning
    parts = typed.SAM3_PX, typed.SAM3_SHARED
    try:
        with with_models(sam3=sam3, yoloe=(yoloe, None)):
            for eyes, name in ((sam3, "sam3"), (yoloe, "words")):
                found = right(project, Wish("find weeds", name))
                assert all(f.type == "polygon" for f in found) and set(eyes.shown) == {(SIDE, SIDE)}
                found = right(project, Wish("find weeds, not the soybeans", name, crop="soybean"))
                assert all(abs(f.score - (0.8 if name == "sam3" else 0.8 ** (1 / 3))) < 0.01 for f in found)
            assert yoloe.times == 2  # for six pictures: it is told only when it looks for something else
            # YOLOE is told of weeds in words it knows, and of the crop's rows
            assert yoloe.things == ["weeds", "crop row"] and told[-1] == (("weed", "leafy plant", "bush"), ("crop row",))
            ai.finder(project, "typed", None, Wish("tall grasses, not maize", "words", crop="soybean"))(project.pictures[0].name, 0.5)
            assert yoloe.things == ["tall grasses", "maize"] and told[-1] == (("tall grass",), ("maize",))
            typed.SAM3_PX, typed.SAM3_SHARED = 160, 64  # looks at each picture in four parts
            sam3.shown.clear()
            right(project, Wish("weeds", "sam3"))
            assert set(sam3.shown) == {(160, 160)} and len(sam3.shown) == 12
            plants = ai.find(project, project.pictures[0].name, ai.finder(project, "typed", None, Wish("plants", "sam3")), 0.35)
            left = ai.find(project, project.pictures[0].name, ai.finder(project, "typed", None, Wish("plants, not weeds", "sam3")), 0.35)
            assert len(plants) == len(left) > 20  # of the light ones none is a weed
    finally:
        typed._meaning = real
        typed.SAM3_PX, typed.SAM3_SHARED = parts


def test_vlm(project):
    with with_ollama():
        Ollama.models[VLM] = 1000
        ollama._look_again()
        Ollama.asked.clear()
        found = right(project, Wish("আগাছা খুঁজে বের করো", "vlm", crop="soybean"), near=6)
        assert all(f.type == "rectangle" for f in found)  # no SAM here: boxes
        said = Ollama.asked[0]
        assert "আগাছা খুঁজে বের করো" in said["messages"][0]["content"] and "soybean field" in said["messages"][0]["content"]
        assert (said["options"]["temperature"], said["options"]["repeat_penalty"]) == (0, 1) and said["think"] is False and len(Ollama.asked) == 3
        shown = cv2.imdecode(np.frombuffer(base64.b64decode(said["messages"][0]["images"][0]), np.uint8), cv2.IMREAD_COLOR)
        assert shown.shape[:2] == (SIDE * 2, SIDE * 2)

        parts = typed.VLM_PX, typed.VLM_SHARED
        typed.VLM_PX, typed.VLM_SHARED = 160, 64
        try:
            right(project, Wish("weeds", "vlm"), near=6)
        finally:
            typed.VLM_PX, typed.VLM_SHARED = parts
        assert len(Ollama.asked) == 3 + 12

        look = ai.finder(project, "typed", None, Wish("thistles", "vlm"))  # of weeds it would want to see green
        name = project.pictures[0].name
        box = '{"bbox_2d": [100, 100, 200, 220], "label": "weed"}'
        for answer, count in (("[]", 0), ("", 0), ("I see no weeds.", 0), (f"[{box}, {box}]", 1),
                              (f'[{box}, {{"bbox_2d": [300, 300, 4', 1), (f'[{box}, {{"bbox_2d": [300, 3]}}, {{"bbox_2d": "no"}}, {{"x": 1}}]', 1),
                              ('[{"bbox_2d": [0, 0, 1000, 1000], "label": "weeds"}]', 0), ('[{"bbox_2d": [0, 300, 1000, 850], "label": "weeds"}]', 0), ('[{"bbox_2d": [300, 300, 200, 200], "label": "weed"}]', 1),
                              ('[{"bbox_2d": [900, 900, 5000, 5000], "label": "weed"}]', 1), ('[{"bbox_2d": [10, 10, 10, 50], "label": "weed"}]', 0)):
            Ollama.answer = answer
            assert len(ai.find(project, name, look, 0.35)) == count, answer
        # one that got stuck: of the boxes of one size that follow each other the first counts, and it isn't waited for
        real = [[40, 60, 90, 120], [300, 310, 352, 371], [610, 200, 655, 250]]
        march = [[20 * i, 500, 20 * i + 30, 540 + i % 2] for i in range(40)]
        same = [[700, 700, 760, 770]] * 40
        several = [[i * 90, i * i * 9, i * 90 + 40 + i % 2 * 5, i * i * 9 + 50] for i in range(10)]
        for boxes, left in ((real, 3), (real + march[:3], 6), (real + march[:4], 4), (real + march, 4), (real + same, 4), (real + march + real[:1], 4),
                            (several, 10)):
            assert len(typed._boxes(json.dumps([{"bbox_2d": b} for b in boxes]), [])) == left, boxes
        Ollama.answer = json.dumps([{"bbox_2d": b, "label": "weed"} for b in real + march])
        small = cv2.imencode(".png", np.zeros((8, 8, 3), np.uint8))[1].tobytes()
        given, sure = ollama.look(VLM, "", small, {}, enough=typed._is_stuck)
        assert len(typed._said(given)) == len(real) + typed.STUCK and Ollama.answer.startswith(given)
        pieces = "".join(piece for piece, _ in sure)
        assert pieces.startswith(given) and pieces != given == pieces.strip()
        assert len(ai.find(project, name, look, 0.1)) == 4
        # the first box of an answer is the surest, and what would come too late isn't waited for
        Ollama.answer = json.dumps([{"bbox_2d": box, "label": "weed"} for box in several])
        sure = sorted((f.score for f in ai.find(project, name, look, 0.05)), reverse=True)
        assert np.allclose(sure, [np.exp(-0.1) / (i + 1) ** 0.75 for i in range(10)], atol=0.01), sure
        assert len(ai.find(project, name, look, 0.35)) == 3 and len(ai.find(project, name, look, 0.2)) == 7
        heard = []
        real_look, ollama.look = ollama.look, lambda *a, **k: heard.append(real_look(*a, **k)) or heard[-1]
        try:
            ai.find(project, name, look, 0.35)
        finally:
            ollama.look = real_look
        assert len(typed._said(heard[0][0])) == 4  # the fifth could get 0.3 at most
        # a box round the field's edge is no plant
        edge = np.full((200, 200, 3), 90, np.uint8)
        edge[:, :100] = 0
        for box, count in (((500, 0, 900, 900), 1), ((300, 100, 700, 600), 0), ((450, 100, 700, 600), 1), ((100, 100, 300, 300), 0), ((995, 995, 1000, 1000), 1)):
            Ollama.answer = json.dumps([{"bbox_2d": box, "label": "weed"}])
            assert len(look._ask(edge, 0.35)) == count, box
        Ollama.answer = None

        typed.unload()
        assert not Ollama.loaded and not typed._in_ollama
        del Ollama.models[VLM]
        assert "Ollama could not look at the image" in raises(TrainingProblem, ai.find, project, name, look, 0.35)
    assert "Ollama" in raises(TrainingProblem, ai.find, project, name, look, 0.35)  # it was ended meanwhile


def test_green():
    """Where a weed is said to stand there must be green."""
    from app.services.training_ai import Find

    picture = np.full((100, 100, 3), (110, 150, 170), np.uint8)  # straw
    picture[:, :40] = (40, 120, 60)
    boxes = ((0, 0, 30, 30), (20, 0, 60, 40), (30, 0, 70, 50), (50, 50, 90, 90), (-3, -3, 20, 20), (100, 100, 100, 100))
    for shown, left in ((picture, [0.8, 0.8, 0.4, 0, 0.8, 0]), (np.repeat(picture[..., :1], 3, 2), [0.8] * 6)):  # a band has no colours
        finds = [Find(np.array(box, float), 0.8, "weed", None) for box in boxes]
        typed._less_sure_without_green(shown, finds)
        assert np.allclose([f.score for f in finds], left, atol=0.01), [f.score for f in finds]


def test_all_pictures(project):
    """The finds of a run wait for a person; a flight's map goes first."""
    real = training_jobs.flight_on_gpu, training_jobs.LOOK_EVERY_S
    needed = threading.Event()
    training_jobs.flight_on_gpu = lambda: "the detailed map of flight F1 needs the graphics card" if needed.is_set() else None
    training_jobs.LOOK_EVERY_S = 0.02
    try:
        with with_ollama():
            Ollama.models[VLM] = 1000
            ollama._look_again()
            Ollama.slowly = 0.002
            wish = Wish("weeds", "vlm")
            look = ai.finder(project, "typed", None, wish)
            needed.set()
            assert "has to wait: the detailed map of flight F1" in raises(TrainingProblem, ai.find, project, project.pictures[0].name, look, 0.35)
            needed.clear()

            job = training_jobs.start("label", "t", ["training_examples", "training_label"],
                                      lambda: ai.label_all(project, "typed", 0.35, None, wish), "No.", needs_gpu=True)
            wait(lambda: len(Ollama.asked) and VLM in Ollama.loaded)
            needed.set()
            wait(lambda: job.gave_back.is_set())
            assert VLM not in Ollama.loaded and job.running
            time.sleep(0.1)
            there = len(Ollama.asked)
            time.sleep(0.2)
            assert len(Ollama.asked) == there and VLM not in Ollama.loaded
            needed.clear()
            wait(lambda: not job.running)
            assert job.record.status == "COMPLETED", job.record.error_message
            assert job.result["images"] == len(project.pictures)
            labels = project.all_labels()
            assert job.result["found"] == sum(len(lb.shapes) for lb in labels.values())
            for p in project.pictures:  # some have a part of a weed on their edge besides
                assert len(weeds_in(p)) <= len(labels[p.name].shapes) <= len(weeds_in(p)) + 2
            assert {lb.state for lb in labels.values()} <= {"open", "check"} and all(s.ai for lb in labels.values() for s in lb.shapes)

            Ollama.slowly = 0.02  # a job that is stopped doesn't wait for the answer
            job = training_jobs.start("label", "t", ["training_examples", "training_label"],
                                      lambda: ai.label_all(project, "typed", 0.35, None, wish), "No.", needs_gpu=True)
            there = len(Ollama.asked)
            wait(lambda: len(Ollama.asked) > there)
            training_jobs.stop(job.record.id)
            began = time.monotonic()
            wait(lambda: not job.running)
            assert time.monotonic() - began < 1
            project.drop_ai()
    finally:
        training_jobs.flight_on_gpu, training_jobs.LOOK_EVERY_S = real
        Ollama.slowly = 0.0


def wait(until, seconds: float = 20):
    end = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.005)


def test_download():
    """Through Ollama: fetched, listed, deleted; and what is said without it."""
    def state():
        return next(m for m in training_models.listing() if m["id"] == "vlm")

    ollama._look_again()
    now = state()
    assert now["state"] == "missing" and "needs Ollama" in now["problem"] and now["get"] == ollama.PAGE
    training_models.download("vlm")
    training_models.wait("vlm", 10)
    assert "does not run on this computer" in state()["error"]
    Ollama.models.pop(VLM, None)
    with with_ollama():
        now = state()
        assert (now["state"], now["problem"], now["get"]) == ("missing", None, None) and not training_models.ready("vlm")
        Ollama.slowly = 0.05
        training_models.download("vlm")
        wait(lambda: state()["received_bytes"] >= 300)
        assert state()["state"] == "downloading"
        training_models.wait("vlm", 10)
        now = state()
        assert (now["state"], now["error"]) == ("ready", None) and training_models.ready("vlm") and training_models.need("vlm") is None
        assert ollama.servers()[ollama.USUAL[0]] == {"llama3.2:3b": 2_000_000_000, VLM: 1000}
        training_models.delete("vlm")
        assert state()["state"] == "missing" and VLM not in Ollama.models

        training_models.download("vlm")  # and stopped
        wait(lambda: state()["received_bytes"] >= 300)
        training_models.cancel("vlm")
        training_models.wait("vlm", 10)
        now = state()
        assert (now["state"], now["error"]) == ("missing", None)
        training_models.download("vlm_large")  # which this server doesn't know
        training_models.wait("vlm_large", 10)
        assert "file does not exist" in next(m for m in training_models.listing() if m["id"] == "vlm_large")["error"]
        Ollama.slowly = 0.0


def test_ask_ai():
    """Ask AI writes with a model for text, also when a vision model was downloaded later."""
    from app.config import settings
    from app.services import llm_service

    with with_ollama():
        before, settings.ollama_base_url, settings.ollama_model = (settings.ollama_base_url, settings.ollama_model), ollama.USUAL[0], "mistral:7b"
        try:
            Ollama.models = {VLM: 1000, "llama3.2:3b": 2_000_000_000}  # the newest first
            assert llm_service._resolve_ollama() == (ollama.USUAL[0], "llama3.2:3b")
            Ollama.models = {VLM: 1000}
            assert llm_service._resolve_ollama() == (ollama.USUAL[0], VLM)  # better than none
        finally:
            settings.ollama_base_url, settings.ollama_model = before


def test_words():
    """CLIP's numbers for some texts, as its own program gives them, and the length a model takes."""
    made = clip_words.numbers(["A  photo of a cat", "weed", ""])
    assert made.shape == (3, 77) and made[0][:8].tolist() == [49406, 320, 1125, 539, 320, 2368, 49407, 0]
    assert made[1][:4].tolist() == [49406, 8015, 49407, 0] and made[2][:3].tolist() == [49406, 49407, 0]
    assert clip_words.numbers(["weeds " * 100], 32)[0][-1] == 49407


def main():
    test_sentences()
    test_words()
    test_green()
    project = cut(orthophoto("typed"))
    test_refused(project)
    test_sam3_and_yoloe(project)
    test_vlm(project)
    test_all_pictures(project)
    test_download()
    test_ask_ai()
    print("training typed search: all checks passed")


if __name__ == "__main__":
    main()
