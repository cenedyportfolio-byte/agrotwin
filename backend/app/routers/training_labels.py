"""Training OP (admins): what can be done with the pictures that were cut from
one orthophoto, all sets with the same squares (a "group") together: enhance
them (training_enhance), look at them as a map (training_map), label them by
hand (training_labels) and with AI (training_ai)."""

import functools
from typing import Annotated
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from app import auth, schemas
from app.database import get_db
from app.routers.training import Where, _source
from app.services import training_ai, training_enhance, training_jobs, training_labels, training_map, training_xany
from app.services.training_labels import Changed, Labels, Project, Shape
from app.services.training_service import RGB, Source, TrainingProblem
from app.services.training_typed import Wish
from app.services.training_upscale import METHODS

router = APIRouter(prefix="/api/training/{where}/{source_id}", tags=["training"], dependencies=[Depends(auth.require_admin)])

FOR_EVER = {"Cache-Control": "private, max-age=31536000, immutable"}  # with a version in the address
SHORT = {"Cache-Control": "private, max-age=3600"}
LABELLING = "The AI is labelling these images. Wait for it to finish, or stop it first."


def _project(group: str, source: Source = Depends(_source)) -> Project:
    try:
        return Project(source.root, group)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


def _idle_project(where: Where, source_id: str, project: Project = Depends(_project)) -> Project:
    """For changes to many pictures at once: not while the AI goes through them."""
    job = training_jobs.latest("label", _key(where, source_id, project.group))
    if job and job.running:
        raise HTTPException(409, LABELLING)
    return project


def _key(where: str, source_id: str, group: str) -> str:
    return f"{where}/{source_id}/{group}"


def _start(kind: str, key: str, *args, **more) -> dict:
    try:
        return training_jobs.start(kind, key, *args, **more).to_dict()
    except training_jobs.AlreadyRunning as exc:
        raise HTTPException(409, "This is being done already.") from exc


@router.get("/groups/{group}/jobs/{kind}", response_model=schemas.TrainingJobOut | None)
def get_job(where: Where, source_id: str, group: str, kind: str):
    """The latest job of this kind (enhance, label) for these pictures."""
    job = training_jobs.latest(kind, _key(where, source_id, group))
    return job.to_dict() if job else None


# ── enhancing ────────────────────────────────────────────────────────────────


@router.get("/groups/{group}/compare")
def compare(name: str, method: str, scale: int, x: int = 0, y: int = 0, size: int = Query(256, ge=32, le=384),
            layer: str = "RGB", project: Project = Depends(_project)):
    """A part of one picture of a layer as `method` would make it, to compare (WebP)."""
    folder = (training_enhance.photos(project.root, project.group) if layer in RGB
              else training_enhance.source_of(project.root, project.group, layer))
    if folder is None:
        raise HTTPException(422, f"There are no {layer or 'RGB'} images among these.")
    try:
        return Response(training_enhance.compare(folder, name, method, scale, x, y, size), media_type="image/webp", headers=SHORT)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/groups/{group}/enhance", response_model=schemas.TrainingJobOut, status_code=202)
def enhance(where: Where, source_id: str, payload: schemas.TrainingEnhanceIn, project: Project = Depends(_project)):
    """Makes all pictures of these layers larger, each in a set of its own, and puts them together to one map each."""
    try:
        todo = training_enhance.check(project.root, project.group, payload.method, payload.scale, payload.layers, payload.values)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    return _start("enhance", _key(where, source_id, project.group), ["training_enhance"], functools.partial(
        training_enhance.make, project.root, project.group, payload.method, payload.scale, payload.format, payload.quality,
        payload.layers, payload.values),
        "The images could not be enhanced.", uses=[work.folder for work in todo], needs_gpu=METHODS[payload.method].model is not None)


# ── the map ──────────────────────────────────────────────────────────────────


def _map(map_id: str, group: str, source: Source = Depends(_source)) -> dict:
    found = next((m for m in training_map.maps(source, group) if m["id"] == map_id), None)
    if found is None:
        raise HTTPException(404, "There is no such map")
    return found


@router.get("/groups/{group}/maps", response_model=list[schemas.TrainingMapLayerOut])
def list_maps(group: str, source: Source = Depends(_source)):
    """The maps the pictures were cut from, and the larger ones put together from enhanced pictures."""
    return training_map.maps(source, group)


@router.get("/groups/{group}/maps/{map_id}/tiles/{zoom}/{column}/{row}")
def get_tile(zoom: int, column: int, row: int, found: dict = Depends(_map), db: Session = Depends(get_db)):
    """A part of a map in the orthophoto's pixels: 512 x 512 of them at zoom 0,
    twice as many a side with each step (training_map.tile)."""
    db.close()
    if not -2 <= zoom <= 12:
        raise HTTPException(404, "There is no such zoom")
    return Response(training_map.tile(found["path"], zoom, column, row, found["scale"], found["left"], found["top"], found.get("levels")),
                    media_type="image/webp", headers=FOR_EVER)


@router.get("/groups/{group}/maps/{map_id}/web/tilemeta.json")
def get_web_meta(found: dict = Depends(_map)):
    """For the field's own map: where the map is on the globe."""
    try:
        return training_map.web_meta(found["path"])
    except (ValueError, AttributeError) as exc:  # an orthophoto without coordinates
        raise HTTPException(404, "This map has no coordinates") from exc


@router.get("/groups/{group}/maps/{map_id}/web/{zoom}/{column}/{row}.webp")
def get_web_tile(zoom: int, column: int, row: int, found: dict = Depends(_map), db: Session = Depends(get_db)):
    db.close()
    if not 0 <= zoom <= training_map.FINEST_WEB_ZOOM:
        raise HTTPException(404, "There is no such zoom")
    return Response(training_map.web_tile(found["path"], zoom, column, row), media_type="image/webp", headers=SHORT)


# ── labels ───────────────────────────────────────────────────────────────────


def _labels_out(name: str, labels: Labels) -> dict:
    return {"name": name, "shapes": [{"label": s.label, "type": s.type, "points": s.points, "ai": s.ai, "score": s.score,
                                      "more": s.more} for s in labels.shapes],
            "checked": labels.checked, "state": labels.state, "revision": labels.revision, "others": len(labels.others)}


@router.get("/groups/{group}/labels", response_model=schemas.TrainingLabelsOverviewOut)
def get_labels_overview(project: Project = Depends(_project)):
    """All pictures with how far each is, and the classes."""
    return project.overview()


@router.get("/groups/{group}/labels/images/{name}", response_model=schemas.TrainingLabelsOut)
def get_labels(name: str, project: Project = Depends(_project)):
    try:
        project.picture(name)
        return _labels_out(name, project.readable(name))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/groups/{group}/labels/images/{name}", response_model=schemas.TrainingLabelsOut,
            responses={409: {"model": schemas.TrainingLabelsChangedOut}})
def save_labels(name: str, payload: schemas.TrainingLabelsIn, project: Project = Depends(_project)):
    """Writes the labels of a picture: JSON, and for YOLO and COCO when it is finished."""
    shapes = [Shape(s.label, s.type, tuple(s.points), s.ai, s.score, s.more) for s in payload.shapes]
    try:
        return _labels_out(name, project.save(name, shapes, payload.checked, payload.revision))
    except Changed:
        return JSONResponse(schemas.TrainingLabelsChangedOut(
            detail="The labels of this image were changed meanwhile.", now=_labels_out(name, project.labels(name)),
        ).model_dump(), status_code=409)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/groups/{group}/labels/classes", response_model=schemas.TrainingLabelsOverviewOut)
def set_classes(payload: list[schemas.TrainingClassIn], project: Project = Depends(_idle_project)):
    """Adds, renames, recolours, orders and removes classes. The labels follow."""
    try:
        project.set_classes([c.model_dump() for c in payload])
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    return project.overview()


@router.post("/groups/{group}/labels/finish", response_model=schemas.TrainingChangedOut)
def finish(payload: schemas.TrainingNamesIn, project: Project = Depends(_idle_project)):
    """Says of pictures with labels drawn by a person that they are finished."""
    return {"changed": project.finish(payload.names)}


@router.delete("/groups/{group}/labels/ai", response_model=schemas.TrainingChangedOut)
def drop_ai_labels(project: Project = Depends(_idle_project)):
    """Removes what the AI drew and nobody has looked at."""
    return {"changed": project.drop_ai()}


@router.get("/groups/{group}/labels/map", response_model=schemas.TrainingLabelsOnMapOut)
def get_labels_on_map(project: Project = Depends(_project)):
    """All labels in the orthophoto's pixels."""
    return project.on_map()


@router.post("/groups/{group}/labels/import", response_model=schemas.TrainingImportOut)
def import_labels(files: Annotated[list[UploadFile], File()], replace: Annotated[bool, Form()] = False,
                  project: Project = Depends(_idle_project)):
    """Labels from X-AnyLabeling or LabelMe (JSON), YOLO (TXT, with classes.txt) or COCO, also as a ZIP."""
    if sum(f.size or 0 for f in files) > training_labels.IMPORT_BYTES:
        raise HTTPException(422, "These files are too large. Add the label files without the images.")
    try:
        return training_labels.bring_in(project, [(f.filename or "", f.file.read()) for f in files], replace)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


def _zip(files: list, name: str, db: Session) -> StreamingResponse:
    from app.services.zip_stream import ZipStream

    archive = ZipStream(files, hold_open=False)
    db.close()  # sending can take minutes: no database connection stays taken through it
    return StreamingResponse(archive, media_type="application/zip", headers={
        "Content-Length": str(archive.size), "Content-Disposition": f"attachment; filename*=utf-8''{quote(f'{name}.zip')}"})


def _on_this_computer(request: Request) -> bool:
    """The page is open on the computer AgroTwin runs on."""
    asked = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""  # the first: as the page's server was asked
    return urlsplit(f"//{asked}").hostname in ("localhost", "127.0.0.1", "::1")


@router.get("/groups/{group}/labels/x-anylabeling", response_model=schemas.TrainingProgramOut)
def get_x_anylabeling(request: Request, project: Project = Depends(_project)):
    """Whether the images can be opened in X-AnyLabeling from this page, and how that went."""
    problem = training_xany.problem()
    return {"here": _on_this_computer(request), "problem": problem, "missing": problem == training_xany.MISSING,
            "ended": training_xany.ended(project)}


@router.post("/groups/{group}/labels/x-anylabeling", status_code=204)
def open_x_anylabeling(request: Request, project: Project = Depends(_project), db: Session = Depends(get_db)):
    """Opens the images with their labels in X-AnyLabeling, on the screen of this computer."""
    db.close()
    if not _on_this_computer(request):
        raise HTTPException(422, "X-AnyLabeling opens on the computer AgroTwin runs on. Open this page there.")
    try:
        training_xany.start(project)
    except TrainingProblem as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/groups/{group}/labels/download")
def download_labels(project: Project = Depends(_project), db: Session = Depends(get_db)):
    """The labels alone: JSON, YOLO and COCO."""
    try:
        return _zip(training_labels.own_files(project), project.folder.name, db)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/groups/{group}/dataset")
def download_dataset(set_name: Annotated[str, Query(alias="set")], started: bool = False,
                     val_percent: int = Query(20, ge=0, le=50), boxes: bool = False,
                     project: Project = Depends(_project), db: Session = Depends(get_db)):
    """The finished pictures of a set with their labels, split for training and
    testing, in the YOLO and the COCO form."""
    try:
        return _zip(training_labels.dataset(project, set_name, started, val_percent, boxes), f"{set_name}_dataset", db)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


# ── with AI ──────────────────────────────────────────────────────────────────


@router.post("/groups/{group}/outline", response_model=schemas.TrainingOutlineOut)
def outline(payload: schemas.TrainingOutlineIn, project: Project = Depends(_project), db: Session = Depends(get_db)):
    """The outline of the plant somebody clicked on."""
    db.close()
    try:
        return training_ai.outline(project, payload.name, payload.points, payload.box, payload.set_name, payload.ai)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


def _wish(payload: schemas.TrainingFindIn, source: Source) -> Wish | None:
    return Wish(payload.text, payload.ai or "", payload.label, source.crop) if payload.how == "typed" else None


@router.post("/groups/{group}/find", response_model=list[schemas.TrainingShape])
def find(payload: schemas.TrainingFindOneIn, source: Source = Depends(_source), project: Project = Depends(_project),
         db: Session = Depends(get_db)):
    """What the AI finds in one picture that has no label yet. Nothing is saved."""
    db.close()
    try:
        project.picture(payload.name)
        look = training_ai.finder(project, payload.how, payload.model, _wish(payload, source))
        found = training_ai.find(project, payload.name, look, payload.confidence)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    there = list(project.labels(payload.name).shapes)
    return [{"label": s.label, "type": s.type, "points": s.points, "ai": True, "score": s.score}
            for s in training_labels.without_doubles(found, there)]


@router.post("/groups/{group}/label-all", response_model=schemas.TrainingJobOut, status_code=202)
def label_all(where: Where, source_id: str, payload: schemas.TrainingFindIn, source: Source = Depends(_source),
              project: Project = Depends(_project)):
    """Looks through all unfinished pictures. What it finds waits for a person to check it."""
    wish = _wish(payload, source)
    try:
        training_ai.check_finder(project, payload.how, payload.model, wish)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    return _start("label", _key(where, source_id, project.group), ["training_examples", "training_label"], functools.partial(
        training_ai.label_all, project, payload.how, payload.confidence, payload.model, wish),
        "The AI could not label the images.", uses=[project.folder, *(f for f, _ in project.sets)], needs_gpu=True)
