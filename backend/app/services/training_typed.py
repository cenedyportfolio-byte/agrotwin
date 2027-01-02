"""Training OP's typed search: somebody writes what to look for - "weeds",
"find the tall grass, not the soybeans" - and an AI marks it in the images
(training_ai.finder, how "typed"). One of these does it (NEEDS):

    sam3             SAM 3 (training_sam3): made for words, its outlines are exact
    vlm, vlm_large   Qwen3-VL, an AI that reads and sees (VLM), in Ollama: it is
                     asked in a sentence, and answers with boxes
    words            YOLOE-26 with the part that understands words

SAM 3 and YOLOE take names of things, in English (`asked_for`). Of what is not
wanted they are told too: a plant that looks more like that is left out.

None of them finds all weeds. In 27 images of a soybean field, where 12 weeds had
been marked roughly for this test, Qwen3-VL 4B found 7, and marked one more place
in every third image; YOLOE-26 found 7 too, and marked 2.6 more places in each. So
it is a start for somebody who then corrects it.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from app.services import clip_words, ollama, training_ai, training_jobs, training_models
from app.services.training_ai import Find
from app.services.training_labels import Project
from app.services.training_service import TrainingProblem

log = logging.getLogger(__name__)

NEEDS = {"sam3": ("sam3",), "vlm": ("vlm",), "vlm_large": ("vlm_large",), "words": ("yoloe", "words")}
MOST_WORDS = 8  # things looked for at once
LONGEST_TEXT = 300

# A part of the picture that is looked at, and how much two of them share, in
# its own pixels. Each AI gets it enlarged: small weeds are seen better so.
SAM3_PX, SAM3_SHARED = 576, 128  # enlarged to training_sam3.INPUT
VLM_PX, VLM_SHARED, VLM_ZOOM = 560, 96, 2
VLM_LONGEST = 1500  # pieces of an answer: about 45 boxes
STUCK = 4  # so many boxes of one size after each other: the model only repeats itself
WHOLE = 0.5  # a box that covers so much of the part says "somewhere here": no find
INSIDE = 0.7  # so much of a box must be field, else it is drawn round the field's edge and not round a plant

# So much of its box is green where a weed stands (58 to 96 % in a soybean field).
# These AIs also take heaps of straw (15 %) and bare soil for weeds.
GREEN_WEED = 0.5

# What YOLOE-26 is told instead of a word it hardly knows. In those 27 images it
# found 7 weeds so; with "weed" against "soybean" 5, and more that is none.
SAME_AS = {"weed": ("weed", "leafy plant", "bush")}
CROP_ROW = "crop row"  # it knows that better than what the crop is called
LEAST_SURE = 0.002  # of its own scores: below it are thousands


@dataclass(frozen=True)
class Wish:
    text: str  # as it was typed
    ai: str  # one of NEEDS
    label: str | None = None  # the class the finds get; None: the first one
    crop: str | None = None  # what grows in the field, where that is known


# ---------------------------------------------------------------------------
# what was typed
# ---------------------------------------------------------------------------

_FILLING = re.compile(  # before the name of a thing
    r"(?:please|can|could|you|i|we|want|need|like|to|find|show|me|us|mark|label|detect|locate|outline|select|search|look|see|get|give"
    r"|for|as|where|are|is|there|all|every|each|any|some|the|a|an|of|these|those|single|kinds?|types?)\b[\s:]*", re.IGNORECASE)
_TAIL = re.compile(  # after it: where it is, which these models don't understand
    r"\s+(?:(?:in|on|at|from|within|inside|across|among|amongst|between|near|next\s+to|beside|around|along|under)\s.*"
    r"|(?:(?:that|which)\s+)?(?:are|is)|that|which|here|there|please)\s*$", re.IGNORECASE)
_NOT = re.compile(r"\b(?:but\s+not|and\s+not|not|without|except(?:\s+for)?|excluding|ignore|ignoring|no|instead\s+of|rather\s+than)\b", re.IGNORECASE)
_BETWEEN = re.compile(r"\s*(?:[,;/&+|\n.!?]|\band\b|\bor\b|\bas\s+well\s+as\b|\bbut\b)\s*", re.IGNORECASE)


def asked_for(text: str) -> tuple[list[str], list[str]]:
    """The things that are wanted and those that are not: "find all weeds and
    grass, not the soybeans" is (["weeds", "grass"], ["soybeans"])."""
    wanted: list[str] = []
    unwanted: list[str] = []
    for sentence in re.split(r"[.;!?\n]+", text):
        now = wanted
        for i, part in enumerate(_NOT.split(sentence)):
            now = unwanted if i else wanted  # what follows a "not" in a sentence isn't wanted
            for thing in _BETWEEN.split(part):
                thing = re.sub(r"[\"'“”‘’()\[\]]", " ", thing).strip()
                while (shorter := _TAIL.sub("", thing[filling.end():] if (filling := _FILLING.match(thing)) else thing).strip()) != thing:
                    thing = shorter
                thing = " ".join(thing.split())
                if thing and thing.lower() not in (t.lower() for t in now):
                    now.append(thing)
    return wanted[:MOST_WORDS], [t for t in unwanted if t.lower() not in (w.lower() for w in wanted)][:MOST_WORDS]


def one(thing: str) -> str:
    """Its name for a single one of them: "weeds" is "weed"."""
    name = re.sub(r"leaves$", "leaf", thing.lower())
    if re.search(r"(?:ss|us|is)$", name) or len(name) < 4:
        return name
    return re.sub(r"(?:(?<=ss)es|(?<=sh)es|(?<=ch)es|s)$", "", name)


def _with_crop(wanted: list[str], unwanted: list[str], crop: str | None) -> tuple[list[str], list[str]]:
    """Who asks for weeds doesn't want the crop; and "the crop" is called by its name."""
    if crop:
        unwanted = [crop if one(thing) == "crop" else thing for thing in unwanted]
        if any(one(thing).endswith("weed") for thing in wanted) and not any(one(thing).startswith(crop) for thing in (*wanted, *unwanted)):
            unwanted.append(crop)
    return wanted, unwanted


def check(wish: Wish) -> None:
    """A TrainingProblem when it can't be looked for."""
    text = wish.text.strip()
    if not text:
        raise TrainingProblem("Type what the AI should look for, such as: weeds")
    if len(text) > LONGEST_TEXT:
        raise TrainingProblem(f"This is too long. Use {LONGEST_TEXT} characters at most.")
    if wish.ai not in NEEDS:
        raise TrainingProblem("Choose the AI that looks for it.")
    if wish.ai in ("sam3", "words"):
        name = training_models.CATALOGUE["sam3" if wish.ai == "sam3" else "yoloe"].name
        if not text.isascii() and not re.search(r"[A-Za-z]{3}", text):
            raise TrainingProblem(f"{name} understands only English. Type it in English, or let Qwen3-VL look for it.")
        if not asked_for(text)[0]:
            raise TrainingProblem("Say what to look for, such as: weeds")
    for model in NEEDS[wish.ai]:
        training_models.need(model)


# ---------------------------------------------------------------------------
# looking for it
# ---------------------------------------------------------------------------


class Typed:
    """Finds what was typed (training_ai.find)."""

    def __init__(self, project: Project, wish: Wish):
        check(wish)
        self.wish = wish
        classes = [c["name"] for c in project.classes()]
        if wish.label and wish.label not in classes:
            raise TrainingProblem(f"There is no class {wish.label} any more. Choose another one.")
        self._label = wish.label or classes[0]
        self._folder, _ = training_ai._looked_at(project, None)
        self._wanted, self._unwanted = _with_crop(*asked_for(wish.text), wish.crop)
        self._weeds = any(one(thing).endswith("weed") for thing in self._wanted)
        if wish.ai == "words" and any(one(thing) == "weed" for thing in self._wanted):
            self._unwanted = [*(thing for thing in self._unwanted if one(thing) != wish.crop), CROP_ROW]
        self._said = None  # these things in numbers, for YOLOE
        self.exact = wish.ai == "sam3"  # no other model needs to draw the outlines
        self._look = {"sam3": self._by_sam3, "words": self._by_yoloe}.get(wish.ai, self._by_vlm)

    def __call__(self, name: str, confidence: float) -> list[Find]:
        picture = training_ai._picture(self._folder, name)
        found = self._look(picture, confidence)
        if self._weeds:
            _less_sure_without_green(picture, found)
        found = [f for f in found if f.label not in self._unwanted and f.score >= confidence]
        for f in found:
            f.label = self._label
        return found

    def _by_sam3(self, picture: np.ndarray, confidence: float) -> list[Find]:
        things = [*self._wanted, *self._unwanted]
        with training_ai._model("sam3", "sam3", _load_sam3) as sam3:
            return training_ai._in_parts(picture, lambda part: training_ai._finds(sam3.find(part, things, confidence), things),
                                         SAM3_PX, SAM3_SHARED)

    def _by_yoloe(self, picture: np.ndarray, confidence: float) -> list[Find]:
        """Its scores for words are small, 0.02 is a good one: their cube roots
        (0.27) keep the order, and use the whole scale."""
        things = [*self._wanted, *self._unwanted]
        with training_ai._model("yoloe", "yoloe", training_ai.Similar._load) as (model, _):
            if self._said is None:
                head = model.model.model[-1]
                names = tuple(SAME_AS.get(one(thing), (one(thing),)) for thing in things)
                said = head.get_tpe(_meaning(names).to(next(head.parameters())))
                self._said = said.detach()  # the model is copied with it, which can't be while it is tied to a training
            training_ai.look_for(model, things, self._said)
            found = training_ai._in_parts(picture, lambda part: training_ai._finds(model.predict(
                part, imgsz=training_ai.FINDER_PX, conf=max(confidence**3, LEAST_SURE), verbose=False, retina_masks=True)[0], things))
        for f in found:
            f.score = f.score ** (1 / 3)
        return found

    # ── Qwen3-VL ──

    def _by_vlm(self, picture: np.ndarray, confidence: float) -> list[Find]:
        return training_ai._in_parts(picture, lambda part: self._ask(part, confidence), VLM_PX, VLM_SHARED)

    def _ask(self, part: np.ndarray, confidence: float) -> list[Find]:
        import cv2

        def enough(text: str) -> bool:  # what would still come can't be sure enough
            return _is_stuck(text) or _by_place(len(_said(text)) + 1) < confidence

        _wait_for_flights()
        name = training_models.CATALOGUE[self.wish.ai].file
        if not ollama.is_loaded(name):
            training_ai.free()  # Ollama puts on the GPU what fits there when it loads a model
        _in_ollama.add(name)
        high, wide = part.shape[:2]
        large = cv2.resize(part, (wide * VLM_ZOOM, high * VLM_ZOOM), interpolation=cv2.INTER_CUBIC)
        try:
            text, sure = ollama.look(name, self._question(), cv2.imencode(".jpg", large, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes(),
                                     _FORM, VLM_LONGEST, check=training_jobs.check, enough=enough)
        except ollama.OllamaProblem as exc:
            raise TrainingProblem(f"Ollama could not look at the image: {exc}.") from exc
        field = part.any(2)
        boxes = [(np.array(box) * (wide, high, wide, high) / 1000, score) for box, score in _boxes(text, sure)]
        return [Find(box, score, self._label, None) for box, score in boxes if _share(field, box) >= INSIDE]

    def _question(self) -> str:
        """It has to be told what weeds look like, and that they aren't everywhere:
        else it draws one box round the whole picture. And it finds more when what
        is wanted is named than when the whole sentence is given to it."""
        crop = self.wish.crop or "crop"
        wanted = " and ".join(f"every {one(thing)} or clump of {thing}" for thing in self._wanted)
        if not self.wish.text.isascii() or not wanted:  # another language
            wanted = f"every plant, clump of plants or thing that is meant by “{self.wish.text.strip()}”"
        unwanted = [thing for thing in self._unwanted if one(thing) != crop]
        return (f"This photo of a {crop} field was taken by a drone, looking straight down. The {crop} plants stand in regular rows. "
                "Weeds grow in clumps that do not follow the rows: their green is often lighter, their leaves are finer and closer "
                f"together. Straw, bare soil and shadows are no weeds. Locate {wanted}, each with its own tight box. "
                + (f"Leave out {' and '.join(unwanted)}. " if unwanted else "")
                + f"Most of the photo is {crop}, so no box covers the whole photo. Report bbox_2d and label in JSON. Answer [] when "
                "there is none.")


_FORM = {"type": "array", "items": {
    "type": "object", "required": ["bbox_2d", "label"],
    "properties": {"bbox_2d": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4}, "label": {"type": "string"}}}}


def _said(text: str) -> list[tuple[re.Match, tuple[float, ...]]]:
    """Every box of an answer, in thousandths of the picture, and where it stands in the text."""
    out = []
    for said in re.finditer(r"\{[^{}]*\}", text):
        try:
            a, b, c, d = (min(max(float(v), 0), 1000) for v in json.loads(said[0])["bbox_2d"])
        except (ValueError, LookupError, TypeError):
            continue
        out.append((said, (min(a, c), min(b, d), max(a, c), max(b, d))))
    return out


def _stuck(boxes: list[tuple[float, ...]]) -> set[int]:
    """Which boxes a model wrote only because it was stuck: these AIs then go on
    with boxes of one size. The first may be real."""
    out: set[int] = set()
    first = 0
    for i in range(1, len(boxes) + 1):
        if i < len(boxes):
            a, b, c, d = np.subtract(boxes[i], boxes[i - 1])
            if max(abs(c - a), abs(d - b)) <= 2:  # 2: they are rounded
                continue
        if i - first >= STUCK:
            out.update(range(first + 1, i))
        first = i
    return out


def _is_stuck(text: str) -> bool:
    """The answer so far ends in such boxes: nothing more will come of it."""
    boxes = [box for _, box in _said(text)]
    return len(boxes) - 1 in _stuck(boxes)


def _by_place(place: int) -> float:
    """How much the place of a box in the answer leaves of its sureness. What the
    model sees best comes first; then it goes on with whatever stands nearby."""
    return place**-0.75


def _boxes(text: str, sure: list[tuple[str, float]]) -> list[tuple[tuple[float, ...], float]]:
    """The boxes of an answer that count, and how sure the model was of each: of
    the numbers it wrote, and by its place. An answer that was cut off counts as
    far as it goes."""
    pieces = "".join(piece for piece, _ in sure)  # when it was told to stop, the last spaces may be missing in the text
    ends = np.cumsum([len(piece) for piece, _ in sure]) if pieces.startswith(text) else None
    every = _said(text)
    repeated = _stuck([box for _, box in every])
    out = []
    for i, (said, box) in enumerate(every):
        size = (box[2] - box[0]) * (box[3] - box[1]) / 1000**2
        if i in repeated or not 0 < size < WHOLE or any(box == other for other, _ in out):
            continue
        score = 0.5
        if ends is not None:
            mine = [math.log(max(p, 1e-6)) for (piece, p), end in zip(sure, ends)
                    if said.start() < end <= said.end() and any(ch.isdigit() for ch in piece)]
            score = math.exp(sum(mine) / len(mine)) if mine else score
        out.append((box, score * _by_place(len(out) + 1)))
    return out


def _less_sure_without_green(picture: np.ndarray, found: list[Find]) -> None:
    b, g, r = (picture[..., i].astype(np.float32) for i in range(3))
    green = (2 * g - r - b) / np.maximum(r + g + b, 1) > training_ai.GREEN
    if green.mean() < 0.01:  # a band, or an index: there is no green to go by
        return
    for f in found:
        f.score *= min(_share(green, f.box) / GREEN_WEED, 1.0)


def _share(there: np.ndarray, box: np.ndarray) -> float:
    """How much of the box is `there`."""
    a, b, c, d = np.round(np.maximum(box, 0)).astype(int)
    inside = there[b : max(d, b + 1), a : max(c, a + 1)]
    return float(inside.mean()) if inside.size else 0.0


# ---------------------------------------------------------------------------
# the models
# ---------------------------------------------------------------------------


def _load_sam3(device: str):
    from app.services import training_sam3

    return training_sam3.Sam3(training_models.need("sam3"), device)


@lru_cache(maxsize=16)
def _meaning(things: tuple[tuple[str, ...], ...]):
    """What things mean, as MobileCLIP2 puts it in numbers: each the mean of what its names mean."""
    import torch

    path = training_models.need("words")
    understands = torch.jit._serialization.load(str(path), map_location="cpu")  # it takes a moment: no need for the GPU
    of_one_length = torch.nn.functional.normalize
    with torch.inference_mode():
        said = torch.stack([of_one_length(understands(torch.from_numpy(clip_words.numbers(names)))).mean(0) for names in things])
    return of_one_length(said.clone())[None]


_in_ollama: set[str] = set()  # the models that were loaded there for this


def unload() -> None:
    """Gives back the GPU's memory that Ollama took for this."""
    while _in_ollama:
        ollama.unload(_in_ollama.pop())


training_jobs.give_back.append(unload)


def _wait_for_flights() -> None:
    """Ollama can't be told to leave the GPU to a flight's map: a job waits, a person is told."""
    if training_jobs.inside():
        training_jobs.give_way()
    elif why := training_jobs.flight_on_gpu():
        raise TrainingProblem(f"The AI has to wait: {why}. Try again when the map is ready.")
