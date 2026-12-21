"""Places on the field map that Ask AI may point to.

The field map's Ask AI panel shows the places an answer talks about as
numbered pins. The assistant never gives coordinates of its own: it gets a
numbered list of places the app has measured, or the farmer typed, and refers
to them by tag ([P3]). `resolve` turns the tags it used into pins and drops
any tag that is not on the list. The places:

- the zones the crop-health check flagged (problem and attention areas), weed
  candidates and trained-model finds, worst first;
- the ground control targets (the small markers only when the question asks);
- parts of the field (near its north edge, its corners, the middle), from the
  field's outline;
- photos the question names ("DJI_0042", "photo 42");
- coordinates typed in the question ("36.0957, -85.5826").

`pick_for_question` chooses places from the question's words alone: the pins
of the template answers (no local model running), added after the places a
model answer names, so "where are the problem areas?" pins all of them.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass

import numpy as np
from shapely.geometry import Point, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform, unary_union

from app import models

MAX_ZONES = 25  # the worst flagged zones offered to the model
MAX_TARGETS = 12
MAX_MARKERS = 20
MAX_PHOTOS = 5
MAX_POINTS = 3
MAX_PICKS = 10  # places of one kind picked from the question's words
MAX_PINS = 15  # pins on one answer

M_PER_DEG_LAT = 110_540.0
M_PER_DEG_LON = 111_320.0  # at the equator; times cos(latitude)
ACRE_M2 = 4046.86
MARKER_MAX_M = 0.3  # smaller targets are markers (isMarker in frontend/lib/types.ts)

ZONE_KINDS = ("problem", "attention", "weed", "model")
_ZONE_TYPE = {"bare_soil": "bare soil", "low_crop_density": "thin crop", "patchy_vegetation": "uneven growth"}
# worst first: what to walk to before the rest
_ZONE_RANK = {("problem", "high"): 0, ("problem", "medium"): 1, ("attention", "low"): 2}

_PART_NAME = {"n": "north", "ne": "north-east", "e": "east", "se": "south-east", "s": "south",
              "sw": "south-west", "w": "west", "nw": "north-west", "mid": "middle"}
_DIRECTION = {"n": (0, 1), "ne": (1, 1), "e": (1, 0), "se": (1, -1), "s": (0, -1), "sw": (-1, -1),
              "w": (-1, 0), "nw": (-1, 1)}
# a part asked for, and the field's thirds it covers
_PART_COVERS = {"n": {"n", "ne", "nw"}, "s": {"s", "se", "sw"}, "e": {"e", "ne", "se"}, "w": {"w", "nw", "sw"},
                "ne": {"ne"}, "nw": {"nw"}, "se": {"se"}, "sw": {"sw"}, "mid": {"mid"}}
# corners before the single directions, so "north-east" is not also "north" and "east"
_DIRECTION_WORDS = [
    ("ne", r"\bnorth[\s-]*east"), ("nw", r"\bnorth[\s-]*west"), ("se", r"\bsouth[\s-]*east"),
    ("sw", r"\bsouth[\s-]*west"), ("n", r"\bnorth(?:ern)?\b"), ("s", r"\bsouth(?:ern)?\b"),
    ("e", r"\beast(?:ern)?\b"), ("w", r"\bwest(?:ern)?\b"), ("mid", r"\b(?:middle|cent(?:er|re)|central)\b"),
]
_ASKS = {
    "weed": r"\bweed|between the rows|\binter-?rows?\b",
    "model": r"\bmodel\b|\bdetector\b",
    "problem": r"\bproblem|\bworst\b|\bbad\b|\bpoor\b|\bred\b|\bissues?\b|\bthin\b|\bbare\b|\bdamage|\bstress|\bsick",
    "attention": r"\battention\b|\byellow\b|\buneven\b|\bpatchy\b",
    "zones": r"\bscout|\binspect|\bcheck\b|\bspots?\b|\bzones?\b|\bareas?\b|\bflagged\b|\bwalk\b|\bvisit\b|\bwhere should\b",
    "target": r"\bgcps?\b|\btargets?\b|ground control|checkerboard|control points?|\bmarkers?\b",
    "marker": r"\bmarkers?\b",
}

# "36.0957, -85.5826" (or the other way round, or without the comma)
_COORDS = re.compile(r"(?<![\d.])(-?\d{1,3}\.\d{3,})\s*(?:,|;|\s)\s*(-?\d{1,3}\.\d{3,})(?![\d.])")
# "photo 42", "image #42"; DJI names end in a 4-digit shot number: DJI_<datetime>_0042_D.JPG
_PHOTO_NUMBER = re.compile(r"\b(?:photo|image|picture|frame|shot)s?\s*(?:#|no\.?|number)?\s*(\d{1,5})\b", re.I)
_SHOT_NUMBER = re.compile(r"_(\d{4})(?:_[A-Za-z]+)?\.[A-Za-z0-9]+$")
_NAME_TOKEN = re.compile(r"\b(?=[\w-]*[A-Za-z_])(?=(?:[\w-]*\d){3})[\w-]{5,}\b")

_TAG_TEXT = r"\[\s*P(?:lace)?\s*#?\s*(\d{1,3})\s*\]"
TAG = re.compile(_TAG_TEXT, re.I)
_BOLD_TAG = re.compile(r"\*\*\s*(" + _TAG_TEXT.replace("(\\d", "(?:\\d") + r")\s*\*\*", re.I)
_DROPPED = "\x00"  # where a tag that is not on the list was


@dataclass(eq=False)
class Place:
    kind: str  # problem | attention | weed | model | target | part | photo | point
    label: str
    detail: str
    lat: float
    lon: float
    ref_id: str | None = None  # the zone's or target's id
    part: str | None = None  # the field's third it lies in (n, ne, ..., mid), or the part it names

    def as_dict(self, n: int) -> dict:
        return {"n": n, "kind": self.kind, "label": self.label, "detail": self.detail,
                "lat": round(self.lat, 7), "lon": round(self.lon, 7), "ref_id": self.ref_id}


class _Frame:
    """Metres east and north of a point: good to a few centimetres across a field."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = M_PER_DEG_LON * math.cos(math.radians(lat0))

    def xy(self, lon, lat, z=None):
        """Also for shapely's transform, which passes all x and y (and z) at once."""
        if not isinstance(lon, (int, float)):
            lon, lat = np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * M_PER_DEG_LAT

    def lonlat(self, x: float, y: float) -> tuple[float, float]:
        return self.lon0 + x / self.kx, self.lat0 + y / M_PER_DEG_LAT

    def local(self, geom: BaseGeometry) -> BaseGeometry:
        return transform(self.xy, geom)


class _Field:
    """The field's outline in metres, to say where in the field something is."""

    def __init__(self, outline: BaseGeometry | None, frame: _Frame):
        self.frame = frame
        self.outline = frame.local(outline) if outline is not None else None
        self.box = self.outline.bounds if self.outline is not None else None

    def part(self, x: float, y: float) -> str | None:
        if self.box is None:
            return None
        minx, miny, maxx, maxy = self.box
        col = min(2, max(0, int(3 * (x - minx) / max(maxx - minx, 1e-9))))
        row = min(2, max(0, int(3 * (y - miny) / max(maxy - miny, 1e-9))))
        return (("sw", "s", "se"), ("w", "mid", "e"), ("nw", "n", "ne"))[row][col]

    def where(self, x: float, y: float) -> str:
        part = self.part(x, y)
        if part is None:
            return ""
        return "middle of the field" if part == "mid" else f"{_PART_NAME[part]} part of the field"


def _outline(field: models.Field) -> BaseGeometry | None:
    """The field's outline as one polygon (the largest piece of a multi-part one)."""
    if not field.boundary_geojson:
        return None
    try:
        data = json.loads(field.boundary_geojson)
        if data.get("type") == "FeatureCollection":
            geom = unary_union([shape(f["geometry"]) for f in data["features"] if f.get("geometry")])
        else:
            geom = shape(data.get("geometry", data) if data.get("type") == "Feature" else data)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if geom.is_empty:
        return None
    if geom.geom_type == "MultiPolygon":
        geom = max(geom.geoms, key=lambda g: g.area)
    return geom if geom.geom_type == "Polygon" else None


def _area_text(m2: float) -> str:
    if m2 >= ACRE_M2:
        return f"about {m2 / ACRE_M2:.1f} acres"
    return f"about {max(1, round(m2, -1 if m2 >= 100 else 0)):,.0f} m²"


def _zone_place(zone: models.DetectionZone, fld: _Field) -> tuple[tuple, Place] | None:
    try:
        geom = shape(json.loads(zone.geometry_geojson))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if geom.is_empty:
        return None
    inside = geom.representative_point()  # in the zone, also for an L-shaped one
    local = fld.frame.local(geom)
    x, y = fld.frame.xy(inside.x, inside.y)
    if zone.type == "weed_candidate":
        kind, label, rank = "weed", "Weed candidate: plants between the rows", 4 if zone.severity == "medium" else 5
    elif ":" in zone.type:
        model_name, what = zone.type.split(":", 1)
        kind, label, rank = "model", f"Found by the model {model_name}: {what.replace('_', ' ')}", 3
    else:
        kind = "problem" if zone.severity in ("high", "medium") else "attention"
        what = _ZONE_TYPE.get(zone.type, zone.type.replace("_", " "))
        label = f"Problem area: {what}" if kind == "problem" else f"Needs attention: {what}"
        rank = _ZONE_RANK.get((kind, zone.severity), 2)
    detail = " · ".join(t for t in (f"{zone.severity} severity", _area_text(local.area), fld.where(x, y)) if t)
    place = Place(kind, label, detail, inside.y, inside.x, ref_id=zone.id, part=fld.part(x, y))
    return (rank, -local.area), place


def _target_place(gcp: models.GroundControlPoint) -> Place:
    if gcp.source == "surveyed":
        return Place("target", f"Surveyed point {gcp.name}", "from your GCP file" + (" (RTK)" if gcp.rtk else ""),
                     gcp.lat, gcp.lon, ref_id=gcp.id)
    marker = gcp.size_m is not None and gcp.size_m < MARKER_MAX_M
    return Place("target", f"{'Marker' if marker else 'Ground target'} {gcp.name}", "found in the map",
                 gcp.lat, gcp.lon, ref_id=gcp.id)


def _part_places(fld: _Field) -> list[Place]:
    """Near each edge and corner of the field, and its middle: points inside the outline."""
    if fld.outline is None:
        return []
    out = []
    middle = fld.outline.centroid
    if not fld.outline.contains(middle):
        middle = fld.outline.representative_point()
    cx, cy = middle.x, middle.y
    lon, lat = fld.frame.lonlat(cx, cy)
    out.append(Place("part", "Middle of the field", "", lat, lon, part="mid"))
    coords = list(fld.outline.exterior.coords)
    for key, (dx, dy) in _DIRECTION.items():
        vx, vy = max(coords, key=lambda c: c[0] * dx + c[1] * dy)
        for t in (0.15, 0.3, 0.5):  # a little way in from the outline
            x, y = vx + (cx - vx) * t, vy + (cy - vy) * t
            if fld.outline.contains(Point(x, y)):
                break
        else:
            continue
        name = _PART_NAME[key]
        label = f"{name[0].upper()}{name[1:]} corner of the field" if len(key) == 2 else f"Near the {name} edge of the field"
        lon, lat = fld.frame.lonlat(x, y)
        out.append(Place("part", label, "", lat, lon, part=key))
    return out


def _typed_points(question: str, fld: _Field) -> list[Place]:
    out = []
    for a, b in _COORDS.findall(question):
        a, b = float(a), float(b)
        # latitude first, or the other way round: in the US a longitude like -85.6 is
        # also a valid latitude, so take the reading nearer the field
        readings = [(lat, lon) for lat, lon in ((a, b), (b, a)) if abs(lat) <= 90 and abs(lon) <= 180]
        if not readings:
            continue
        lat, lon = min(readings, key=lambda r: abs(r[0] - fld.frame.lat0) + abs(r[1] - fld.frame.lon0))
        detail = ""
        if fld.outline is not None:
            x, y = fld.frame.xy(lon, lat)
            if fld.outline.contains(Point(x, y)):
                detail = f"inside the field, {fld.where(x, y)}"
            else:
                gap = fld.outline.distance(Point(x, y))
                far = f"{gap / 1000:,.1f} km" if gap >= 1000 else f"{gap:,.0f} m"
                detail = f"outside the field, about {far} from its edge"
        out.append(Place("point", f"Your point {lat:.6f}, {lon:.6f}", detail, lat, lon))
        if len(out) == MAX_POINTS:
            break
    return out


def _named_photos(question: str, survey: models.Survey) -> list[Place]:
    """Photos the question names: by shot number ("photo 42") or part of the file name."""
    text = _COORDS.sub(" ", question)  # "36.0957" is no photo name
    numbers = {int(n) for n in _PHOTO_NUMBER.findall(text)}
    tokens = [t.lower() for t in _NAME_TOKEN.findall(text)]
    if not numbers and not tokens:
        return []
    frames: dict[str, models.SurveyImage] = {}  # one photo per shutter release: the RGB one when there is one
    for img in survey.images:
        if img.lat is None or img.lon is None:
            continue
        key = img.frame_key or img.id
        if key not in frames or (img.band == "RGB" and frames[key].band != "RGB"):
            frames[key] = img
    out = []
    for img in sorted(frames.values(), key=lambda i: i.filename):
        shot = _SHOT_NUMBER.search(img.filename)
        name = img.filename.lower()
        if (shot and int(shot.group(1)) in numbers) or any(t in name for t in tokens):
            when = f"taken at {img.captured_at:%H:%M:%S}" if img.captured_at else "where it was taken"
            out.append(Place("photo", f"Photo {img.filename}", when, img.lat, img.lon, ref_id=img.id))
            if len(out) == MAX_PHOTOS:
                break
    return out


def candidates(survey: models.Survey, field: models.Field, result: models.AnalysisResult | None,
               question: str) -> list[Place]:
    """Every place this answer may point to, numbered by their order here (P1, P2, ...)."""
    outline = _outline(field)
    if outline is not None:
        lat0, lon0 = outline.centroid.y, outline.centroid.x
    elif field.center_lat is not None and field.center_lon is not None:
        lat0, lon0 = field.center_lat, field.center_lon
    else:
        lat0, lon0 = 0.0, 0.0
    fld = _Field(outline, _Frame(lat0, lon0))

    zones = [z for z in (_zone_place(d, fld) for d in (result.detections if result else [])) if z]
    zones.sort(key=lambda z: z[0])
    asks_markers = bool(re.search(_ASKS["marker"], question, re.I))
    targets = [_target_place(g) for g in sorted(survey.gcps, key=lambda g: g.name)]
    gcps = [t for t in targets if not t.label.startswith("Marker ")][:MAX_TARGETS]
    markers = [t for t in targets if t.label.startswith("Marker ")][:MAX_MARKERS] if asks_markers else []
    return ([z for _, z in zones[:MAX_ZONES]] + gcps + markers + _part_places(fld)
            + _named_photos(question, survey) + _typed_points(question, fld))


def _asked_parts(question: str) -> set[str]:
    q, keys = question.lower(), set()
    for key, pattern in _DIRECTION_WORDS:
        if re.search(pattern, q):
            keys.add(key)
            q = re.sub(pattern, " ", q)
    return keys


def pick_for_question(cands: list[Place], question: str) -> list[Place]:
    """The places a question asks about, from its words alone."""
    asks = {name for name, pattern in _ASKS.items() if re.search(pattern, question, re.I)}
    parts = _asked_parts(question)
    kinds: set[str] = set()
    if "weed" in asks:
        kinds |= {"weed", "model"}
    if "model" in asks:
        kinds.add("model")
    if "problem" in asks:
        kinds.add("problem")
    if "attention" in asks:
        kinds.add("attention")
    if not kinds and "zones" in asks:
        kinds = set(ZONE_KINDS)
    covered = set().union(*(_PART_COVERS[p] for p in parts)) if parts else None
    picks = [p for p in cands if p.kind in kinds and (covered is None or p.part in covered)][:MAX_PICKS]
    if "target" in asks:
        picks += [p for p in cands if p.kind == "target"][:MAX_PICKS]
    if parts and not picks:  # the part itself, when nothing asked for lies in it
        picks += [p for p in cands if p.kind == "part" and p.part in parts]
    picks += [p for p in cands if p.kind in ("photo", "point")]  # only there because the question names them
    return picks[:MAX_PINS]


def prompt_text(cands: list[Place]) -> str:
    """The numbered list for the model, with how to point at a place."""
    lines = "\n".join(f"[P{n}] {p.label}" + (f" — {p.detail}" if p.detail else "") for n, p in enumerate(cands, 1))
    return (
        "Places on the field map, which the farmer is looking at. To point at a place, write its tag, like [P3], "
        "right after you mention it: the app puts a numbered pin there. Only these places exist: never write "
        "coordinates, and never point at a place that is not in this list.\n" + lines
    )


def describe(picks: list[Place], cands: list[Place]) -> str:
    """The template's answer to a question about places only (no local model running)."""
    number = {id(p): n for n, p in enumerate(cands, 1)}
    tags = [f"[P{number[id(p)]}]" for p in picks if id(p) in number]
    if len(tags) == 1:
        place = picks[0]
        what = place.label[0].lower() + place.label[1:] if place.kind == "part" else place.label
        return f"Here it is on the map: {tags[0]} {what}" + (f" ({place.detail})." if place.detail else ".")
    return f"They're marked on the map: {', '.join(tags[:-1])} and {tags[-1]}."


def _close_gap(m: re.Match) -> str:
    """Nothing at the start or end of a line, before punctuation or after "("; else one space."""
    s, i, j = m.string, m.start(), m.end()
    return "" if j == len(s) or s[j] in ".,;:!?)\n" or i == 0 or s[i - 1] in "(\n" else " "


def resolve(answer: str, cands: list[Place], picks: list[Place], limit: int = MAX_PINS) -> tuple[str, list[Place]]:
    """The answer with its tags renumbered 1, 2, ... in the order they first
    appear (tags not on the list removed), and the places to pin: those, then
    the places the question asked for that the answer did not name. Those get
    a closing line with their numbers, so every pin has one in the text."""
    order: list[int] = []

    def renumber(m: re.Match) -> str:
        i = int(m.group(1)) - 1
        if not 0 <= i < len(cands):
            return _DROPPED
        if i not in order:
            if len(order) >= limit:
                return _DROPPED
            order.append(i)
        return f"[P{order.index(i) + 1}]"

    text = TAG.sub(renumber, _BOLD_TAG.sub(r"\1", answer))  # a bold tag is a plain tag
    # close the gap a removed tag leaves: "(\0)", "here \0." and "near \0 the gate"
    text = re.sub(rf"[ \t]*\([ \t]*(?:{_DROPPED}[ \t]*)+\)", "", text)
    text = re.sub(rf"[ \t]*(?:{_DROPPED}[ \t]*)+", _close_gap, text)
    index = {id(p): i for i, p in enumerate(cands)}
    named = len(order)
    for p in picks:
        i = index.get(id(p))
        if i is not None and i not in order and len(order) < limit:
            order.append(i)
    added = [f"[P{n}]" for n in range(named + 1, len(order) + 1)]
    if added:
        listed = added[0] if len(added) == 1 else f"{', '.join(added[:-1])} and {added[-1]}"
        text = f"{text.rstrip()}\n\n{'Also marked' if named else 'Marked'} on the map: {listed}."
    return text, [cands[i] for i in order]
