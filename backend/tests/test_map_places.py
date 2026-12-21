"""The field map's Ask AI (map_places): the places an answer may point to,
the places a question asks for, the answer's tags turned into pins, the
model's prompt, and the API. No local model is called: it is stubbed.

Run from backend/: python -m tests.test_map_places
"""

import json
import math
import os
import tempfile
from datetime import datetime
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-places-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"

from fastapi.testclient import TestClient  # noqa: E402
from shapely.geometry import Point, shape  # noqa: E402

from app import auth, models  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import llm_service, map_places  # noqa: E402

LAT0, LON0 = 36.0956, -85.5826  # the field's middle


def at(x: float, y: float) -> list[float]:
    """[lon, lat] of a point x metres east and y metres north of the middle."""
    return [LON0 + x / (111_320 * math.cos(math.radians(LAT0))), LAT0 + y / 110_540]


def square(x: float, y: float, side: float) -> dict:
    h = side / 2
    ring = [at(x - h, y - h), at(x + h, y - h), at(x + h, y + h), at(x - h, y + h), at(x - h, y - h)]
    return {"type": "Polygon", "coordinates": [ring]}


# zones: (type, severity, x, y, side), with the part of the field they lie in
ZONES = [
    ("bare_soil", "high", -35, 80, 10, "nw"),
    ("low_crop_density", "medium", 0, 0, 20, "mid"),
    ("patchy_vegetation", "low", 35, -80, 12, "se"),
    ("weed_candidate", "medium", 0, 85, 4, "n"),
    ("yolo:thistle", "low", -30, -85, 3, "sw"),
    ("bare_soil", "high", 40, 90, 6, "ne"),
]


def make_flight(db):
    farmer = models.User(email="ann@example.com", name="ann", role="farmer", is_active=True,
                         password_hash=auth.hash_password("field-test-123"))
    db.add(farmer)
    db.flush()
    farm = models.Farm(name="Ditty Road", owner_id=farmer.id)
    db.add(farm)
    db.flush()
    # 100 m east-west, 200 m north-south; heights in the outline, as a KML file has them
    ring = [at(-50, -100) + [0], at(50, -100) + [0], at(50, 100) + [0], at(-50, 100) + [0], at(-50, -100) + [0]]
    field = models.Field(farm_id=farm.id, name="test12", boundary_geojson=json.dumps({"type": "Polygon", "coordinates": [ring]}),
                         center_lat=LAT0, center_lon=LON0, area_hectares=2.0)
    db.add(field)
    db.flush()
    survey = models.Survey(field_id=field.id, name="60 feet", image_count=4, status="COMPLETED")
    db.add(survey)
    db.flush()
    for name, band, key, xy, when in (
        ("DJI_20260603170812_0012_D.JPG", "RGB", "DJI_20260603170812_0012", (10, 10), datetime(2026, 6, 3, 17, 8, 12)),
        ("DJI_20260603170812_0012_MS_NIR.TIF", "NIR", "DJI_20260603170812_0012", (10, 10), None),
        ("DJI_20260603170815_0013_D.JPG", "RGB", "DJI_20260603170815_0013", (10, 30), None),
        ("DJI_20260603170818_0014_D.JPG", "RGB", "DJI_20260603170818_0014", None, None),
    ):
        lon, lat = at(*xy) if xy else (None, None)
        db.add(models.SurveyImage(survey_id=survey.id, filename=name, file_path=f"/photos/{name}", band=band,
                                  frame_key=key, lat=lat, lon=lon, captured_at=when))
    for name, xy, source, size, rtk in (("GCP NW", (-45, 95), "detected", 0.5, None),
                                        ("GCP SE", (45, -95), "surveyed", None, True),
                                        ("M1", (0, 50), "detected", 0.17, None)):
        lon, lat = at(*xy)
        db.add(models.GroundControlPoint(survey_id=survey.id, name=name, lat=lat, lon=lon, source=source,
                                         size_m=size, rtk=rtk))
    result = models.AnalysisResult(survey_id=survey.id, healthy_area_percent=60, attention_area_percent=39,
                                   problem_area_percent=1, method="exg_map", is_mock=False)
    db.add(result)
    db.flush()
    for kind, severity, x, y, side, _ in ZONES:
        db.add(models.DetectionZone(analysis_result_id=result.id, type=kind, severity=severity, confidence=0.7,
                                    geometry_geojson=json.dumps(square(x, y, side))))
    db.commit()
    db.refresh(survey)
    return farmer, field, survey, result


def test_candidates(field, survey, result):
    cands = map_places.candidates(survey, field, result, "How is my field doing?")
    zones = cands[:6]
    # worst first: the high-severity problem areas (bigger first), the medium one, attention, model, weeds
    assert [p.kind for p in zones] == ["problem", "problem", "problem", "attention", "model", "weed"], [p.kind for p in zones]
    stored = {z.id: z for z in result.detections}
    order = [ZONES[0], ZONES[5], ZONES[1], ZONES[2], ZONES[4], ZONES[3]]
    for place, (kind, severity, *_rest, part) in zip(zones, order):
        zone = stored[place.ref_id]
        assert (zone.type, zone.severity) == (kind, severity)
        assert shape(json.loads(zone.geometry_geojson)).contains(Point(place.lon, place.lat)), place.label
        assert place.part == part, (place.label, place.part, part)
    assert zones[0].label == "Problem area: bare soil"
    assert zones[0].detail == "high severity · about 100 m² · north-west part of the field", zones[0].detail
    assert zones[2].detail == "medium severity · about 400 m² · middle of the field", zones[2].detail
    assert zones[3].label == "Needs attention: uneven growth"
    assert zones[4].label == "Found by the model yolo: thistle"
    assert zones[5].label == "Weed candidate: plants between the rows"

    targets = [p for p in cands if p.kind == "target"]
    assert [(p.label, p.detail) for p in targets] == [("Ground target GCP NW", "found in the map"),
                                                       ("Surveyed point GCP SE", "from your GCP file (RTK)")]
    with_markers = map_places.candidates(survey, field, result, "Where are the markers?")
    assert "Marker M1" in [p.label for p in with_markers]

    parts = {p.part: p for p in cands if p.kind == "part"}
    assert set(parts) == {"mid", "n", "ne", "e", "se", "s", "sw", "w", "nw"}, set(parts)
    outline = shape(json.loads(field.boundary_geojson))
    assert all(outline.contains(Point(p.lon, p.lat)) for p in parts.values())
    assert parts["n"].label == "Near the north edge of the field" and parts["n"].lat > LAT0 + 50 / 110_540
    assert parts["sw"].label == "South-west corner of the field"
    assert parts["sw"].lat < LAT0 and parts["sw"].lon < LON0
    assert parts["mid"].label == "Middle of the field"
    assert len(cands) == 6 + 2 + 9  # no photos or points unless the question names them

    # photos named by shot number or by name; one per shutter release, the RGB one
    photos = [p for p in map_places.candidates(survey, field, result, "Where was photo 12 taken?") if p.kind == "photo"]
    assert [(p.label, p.detail) for p in photos] == [("Photo DJI_20260603170812_0012_D.JPG", "taken at 17:08:12")]
    named = [p.label for p in map_places.candidates(survey, field, result, "show DJI_20260603170815_0013") if p.kind == "photo"]
    assert named == ["Photo DJI_20260603170815_0013_D.JPG"], named
    assert not [p for p in map_places.candidates(survey, field, result, "photo 14 please") if p.kind == "photo"]

    # typed coordinates, either way round; ordinary numbers are none
    def points(q):
        return [p for p in map_places.candidates(survey, field, result, q) if p.kind == "point"]

    inside = points(f"What is at {LAT0:.4f}, {LON0:.4f}?")
    assert len(inside) == 1 and inside[0].detail == "inside the field, middle of the field", inside
    swapped = points(f"and {LON0:.4f} {LAT0:.4f}")
    assert (round(swapped[0].lat, 4), round(swapped[0].lon, 4)) == (LAT0, LON0)
    outside = points(f"{LAT0 + 0.0044:.4f}, {LON0:.4f}")[0]
    gap = 0.0044 * 110_540 - 100
    assert outside.detail == f"outside the field, about {gap:,.0f} m from its edge", (outside.detail, gap)
    assert not points("rows 0.76 0.38 m apart") and not points("photo 12")


def test_picks(field, survey, result):
    def pick(question):
        cands = map_places.candidates(survey, field, result, question)
        return [(p.kind, p.part) if p.kind != "target" else (p.kind, p.label)
                for p in map_places.pick_for_question(cands, question)]

    assert pick("Where are the problem areas?") == [("problem", "nw"), ("problem", "ne"), ("problem", "mid")]
    assert pick("Where are the weeds?") == [("model", "sw"), ("weed", "n")]
    assert [k for k, _ in pick("Where should I scout first?")] == ["problem"] * 3 + ["attention", "model", "weed"]
    assert pick("Any problems in the north part?") == [("problem", "nw"), ("problem", "ne")]
    assert pick("Is there a problem near the north-east corner?") == [("problem", "ne")]
    assert pick("Check the south-west corner") == [("model", "sw")]
    assert pick("Show the ground targets") == [("target", "Ground target GCP NW"), ("target", "Surveyed point GCP SE")]
    assert ("target", "Marker M1") in pick("Where are the markers?")
    assert pick("What's in the north-west corner?") == [("part", "nw")]
    assert pick("Where is the middle of the field?") == [("part", "mid")]
    assert pick("How is my field doing?") == []
    assert pick(f"What is at {LAT0:.4f}, {LON0:.4f}?") == [("point", None)]


def test_tags(field, survey, result):
    cands = map_places.candidates(survey, field, result, "How is my field doing?")
    text, chosen = map_places.resolve("Start at [P3], then **[P1]** and [P99]. Also [p 3] ([P42]).", cands, [])
    assert text == "Start at [P1], then [P2] and. Also [P1].", text
    assert chosen == [cands[2], cands[0]]
    # the places the question asked for come after the ones the answer names
    text, chosen = map_places.resolve("Look here [P2].", cands, [cands[0], cands[1], cands[5]])
    assert text == "Look here [P1].\n\nAlso marked on the map: [P2] and [P3].", text
    assert chosen == [cands[1], cands[0], cands[5]]
    text, chosen = map_places.resolve("Nothing named. ", cands, [cands[4]])
    assert text == "Nothing named.\n\nMarked on the map: [P1]." and chosen == [cands[4]], text
    text, chosen = map_places.resolve(" ".join(f"[P{n}]" for n in range(1, 18)), cands, [], limit=15)
    assert len(chosen) == 15 and "[P16]" not in text and text.endswith("[P15]"), text
    # the template's answer for a question about places only
    parts = [p for p in cands if p.kind == "part"]
    north = next(p for p in parts if p.part == "n")
    assert map_places.describe([north], cands) == f"Here it is on the map: [P{cands.index(north) + 1}] near the north edge of the field."
    assert map_places.describe(cands[:3], cands) == "They're marked on the map: [P1], [P2] and [P3]."


class _FakeResponse:
    status = 200

    def __init__(self, body: dict):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_prompt(field, survey, result):
    """The model gets the numbered places and the rule; its tags become pins."""
    sent = {}

    def fake_urlopen(req, timeout=None):
        sent.update(json.loads(req.data))
        return _FakeResponse({"response": "Walk to [P1] first, then the target [P7]. Skip [P80]."})

    saved = llm_service._resolve_ollama, llm_service.urllib.request.urlopen
    llm_service._resolve_ollama = lambda: ("http://ollama.test", "fake-model")
    llm_service.urllib.request.urlopen = fake_urlopen
    try:
        question = "Where should I scout first?"
        context = llm_service.build_field_context(survey, field, result)
        cands = map_places.candidates(survey, field, result, question)
        picks = map_places.pick_for_question(cands, question)
        answer, responder, _ = llm_service.answer_question(question, context, cands, picks)
    finally:
        llm_service._resolve_ollama, llm_service.urllib.request.urlopen = saved
    assert responder == "ollama:fake-model"
    assert "Places on the field map" in sent["prompt"] and "[P1] Problem area: bare soil — high severity" in sent["prompt"]
    assert "[P7] Ground target GCP NW — found in the map" in sent["prompt"]
    assert "7. The farmer is looking at the field map" in sent["system"]
    assert context["ground_targets"] == {"count": 2, "names": ["GCP NW", "GCP SE"], "small_markers": 1, "from_gcp_file": 1}
    text, chosen = map_places.resolve(answer, cands, picks)
    # then the other zones the question asked for, with their numbers in a closing line
    assert text == "Walk to [P1] first, then the target [P2]. Skip.\n\nAlso marked on the map: [P3], [P4], [P5], [P6] and [P7].", text
    assert chosen[:2] == [cands[0], cands[6]] and len(chosen) == 7

    # without places (the Ask AI page and the phone app): the prompt is as it was
    sent.clear()
    llm_service._resolve_ollama = lambda: ("http://ollama.test", "fake-model")
    llm_service.urllib.request.urlopen = fake_urlopen
    try:
        llm_service.answer_question("How is my field doing?", context)
    finally:
        llm_service._resolve_ollama, llm_service.urllib.request.urlopen = saved
    assert "Places on the field map" not in sent["prompt"] and "7. The farmer" not in sent["system"]


def test_template(field, survey, result):
    context = llm_service.build_field_context(survey, field, result)
    # "where are the ..." no longer always means weeds
    problems = llm_service._template_answer("Where are the problem areas?", context)
    assert "flagged for a look" in problems and "between the crop rows" not in problems, problems
    assert "flagged for a look" in llm_service._template_answer("Where should I scout first?", context)
    assert llm_service._template_answer("Show the ground targets", context).startswith(
        "2 ground control target(s) are on this flight's map: GCP NW, GCP SE. There are also 1 small marker(s).")
    assert llm_service._template_answer("Where is the north end?", context, "Here it is.") == "Here it is."
    assert llm_service._template_answer("How is my field doing?", context).startswith("test12 (soybean)")


def test_api(db, farmer, survey):
    admin = models.User(email="ada@example.com", name="ada", role="admin", is_active=True,
                        password_hash=auth.hash_password("field-test-123"))
    bob = models.User(email="bob@example.com", name="bob", role="farmer", is_active=True,
                      password_hash=auth.hash_password("field-test-123"))
    db.add_all([admin, bob])
    db.flush()
    tokens = {u.name: auth.create_session(db, u) for u in (admin, bob)}
    db.commit()
    client = TestClient(app)  # without "with": the API's startup checks Docker
    saved = llm_service._resolve_ollama
    llm_service._resolve_ollama = lambda: None  # the template answers: never this computer's own model

    def ask(question, who="ada", **extra):
        return client.post(f"/api/analysis/{survey.id}/ask", json={"question": question, **extra},
                           headers={"Authorization": f"Bearer {tokens[who]}"})

    try:
        got = ask("Where are the problem areas?", places=True).json()
        assert got["responder"] == "template"
        assert [(p["n"], p["kind"]) for p in got["places"]] == [(1, "problem"), (2, "problem"), (3, "problem")]
        assert all(abs(p["lat"] - LAT0) < 0.001 and abs(p["lon"] - LON0) < 0.001 for p in got["places"])
        assert got["places"][0]["label"] == "Problem area: bare soil" and got["places"][0]["ref_id"]
        # the answer from the measured numbers says where they are, before the farming notes
        answer = got["answer"]
        assert "\n\nThey're marked on the map: [P1], [P2] and [P3]." in answer, answer
        notes = answer.find("From the knowledge base")
        assert notes == -1 or answer.index("They're marked on the map") < notes, answer
        assert "Also marked" not in answer, answer

        plain = ask("Where are the problem areas?").json()  # the Ask AI page: no places, no tags
        assert plain["places"] == [] and "[P" not in plain["answer"]

        corner = ask("Where is the north-west corner?", places=True).json()
        assert corner["answer"].startswith("Here it is on the map: [P1] north-west corner of the field."), corner["answer"]
        assert [p["label"] for p in corner["places"]] == ["North-west corner of the field"]

        targets = ask("Show the ground targets", places=True).json()
        assert targets["answer"].startswith("2 ground control target(s)")
        assert [p["label"] for p in targets["places"]] == ["Ground target GCP NW", "Surveyed point GCP SE"]

        assert ask("Where are the problem areas?", who="bob", places=True).status_code in (403, 404)
        assert client.post(f"/api/analysis/{survey.id}/ask", json={"question": "hi", "places": True}).status_code == 401
    finally:
        llm_service._resolve_ollama = saved


def main():
    init_db()
    db = SessionLocal()
    try:
        farmer, field, survey, result = make_flight(db)
        test_candidates(field, survey, result)
        test_picks(field, survey, result)
        test_tags(field, survey, result)
        test_prompt(field, survey, result)
        test_template(field, survey, result)
        test_api(db, farmer, survey)
    finally:
        db.close()
    print("map_places: all checks passed")


if __name__ == "__main__":
    main()
