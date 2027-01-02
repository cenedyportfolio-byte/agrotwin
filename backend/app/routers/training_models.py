"""Training OP (admins): the AI models. Those that are downloaded
(training_models), those trained here on one's own labels (training_learn), and
the jobs that run them (training_jobs)."""

import functools
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app import auth, models, schemas
from app.database import get_db
from app.routers.training import IN_USE, _source
from app.services import training_jobs, training_labels, training_learn, training_models, training_orthophotos, training_service
from app.services.training_service import TrainingProblem

router = APIRouter(prefix="/api/training", tags=["training"], dependencies=[Depends(auth.require_admin)])

LEARN = ("learn", "model")  # one training at a time


# ── models from the internet ─────────────────────────────────────────────────


def _known(model_id: str) -> str:
    if model_id not in training_models.CATALOGUE:
        raise HTTPException(404, "There is no such model")
    return model_id


@router.get("/models", response_model=list[schemas.TrainingModelFileOut])
def list_models():
    """The models Training OP can use, and which are on this computer."""
    return training_models.listing()


@router.post("/models/{model_id}/download", response_model=list[schemas.TrainingModelFileOut], status_code=202)
def download_model(model_id: str = Depends(_known)):
    """Fetches the model's file from where its makers offer it. Nothing is fetched without this."""
    try:
        training_models.download(model_id)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    return training_models.listing()


@router.delete("/models/{model_id}/download", status_code=204)
def cancel_download(model_id: str = Depends(_known)):
    """Stops fetching it. What has come already is used when it is started again."""
    training_models.cancel(model_id)


@router.delete("/models/{model_id}", status_code=204)
def delete_model(model_id: str = Depends(_known)):
    from app.services import training_ai

    training_ai.free()  # Windows does not delete a file that is in use
    try:
        training_models.delete(model_id)
    except TrainingProblem as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(409, IN_USE) from exc


# ── models trained here ──────────────────────────────────────────────────────


@router.get("/projects", response_model=list[schemas.TrainingProjectOut])
def list_projects(db: Session = Depends(get_db)):
    """All cut pictures, of every flight and added orthophoto, and how far labelling them is."""
    surveys = db.query(models.Survey).order_by(models.Survey.created_at.desc())
    sources = [("flights", s.id, s.name if s.field is None else f"{s.name} ({s.field.name})", s.field_id,
                training_service.flight(db, s).root) for s in surveys]
    sources += [("orthophotos", o["id"], o["id"], None, found.root) for o in training_orthophotos.listing()
                if (found := training_orthophotos.find(o["id"], db))]
    db.close()
    out = []
    for where, source_id, name, field_id, root in sources:
        out += [{**training_labels.Project(root, group).summary(), "where": where, "source_id": source_id,
                 "source_name": name, "field_id": field_id} for group in training_labels.groups(root)]
    return out


@router.get("/learned", response_model=list[schemas.TrainingLearnedOut])
def list_learned():
    """The models trained here, the newest first."""
    return training_learn.models()


@router.get("/learned/job", response_model=schemas.TrainingJobOut | None)
def get_learn_job():
    job = training_jobs.latest(*LEARN)
    return job.to_dict() if job else None


@router.post("/learned", response_model=schemas.TrainingJobOut, status_code=202)
def learn(payload: schemas.TrainingLearnIn, db: Session = Depends(get_db)):
    """Trains a model on the finished pictures of these groups."""
    projects, origin = [], []
    for wanted in payload.projects:
        source = _source(wanted.where, wanted.source_id, db)
        try:
            projects.append(training_labels.Project(source.root, wanted.group))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        origin.append(source.label)
    kind = {"layer": payload.layer, "method": payload.method, "scale": payload.scale}
    try:
        name = training_learn.check(payload.name, projects, kind, payload.rounds)
        job = training_jobs.start(
            *LEARN, training_learn.STEPS,
            functools.partial(training_learn.learn, name, projects, kind, payload.rounds, origin),
            "The model could not be trained.",
            uses=[folder for p in projects for folder in (p.folder, *(f for f, _ in p.sets))], needs_gpu=True)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    except training_jobs.AlreadyRunning as exc:
        raise HTTPException(409, "Another model is being trained. Wait for it to finish, or stop it first.") from exc
    return job.to_dict()


@router.get("/learned/{name}/download")
def download_learned(name: str):
    """The model's file, for Ultralytics YOLO on another computer."""
    try:
        found = training_learn.model(name)
    except TrainingProblem as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(found["weights"], media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(f'{name}.pt')}"})


@router.delete("/learned/{name}", status_code=204)
def delete_learned(name: str):
    try:
        training_learn.delete(name)
    except TrainingProblem as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(409, IN_USE) from exc


# ── jobs ─────────────────────────────────────────────────────────────────────


@router.post("/jobs/{job_id}/stop", status_code=204)
def stop_job(job_id: str):
    """Ends a job (enhancing, labelling, training) as soon as it can be. What it made so far of a set or a model is deleted."""
    if not training_jobs.stop(job_id):
        raise HTTPException(404, "This job is not running any more")
