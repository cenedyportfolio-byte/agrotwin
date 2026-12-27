"""Training OP (admins): cuts an orthophoto into square pictures for labelling
and for training a model (training_service), its bands and vegetation indices
on the same squares. The orthophoto is a map of a flight, or a file added from
somebody's disk (training_orthophotos)."""

import functools
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session

from app import auth, models, schemas
from app.database import get_db
from app.services import job_runner, processing_service, training_orthophotos, training_service
from app.services.training_service import Options, Source, TrainingProblem

router = APIRouter(prefix="/api/training", tags=["training"], dependencies=[Depends(auth.require_admin)])

Where = Literal["flights", "orthophotos"]
MEDIA_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".tif": "image/tiff"}
BUSY = "Images are being cut from it, or it is being processed. Wait for that to finish, then try again."
IN_USE = "One of the files is in use. Try again in a moment."


def _survey(source_id: str, db: Session) -> models.Survey:
    survey = db.get(models.Survey, source_id)
    if survey is None:
        raise HTTPException(404, "Flight not found")
    return survey


def _source(where: Where, source_id: str, db: Session = Depends(get_db)) -> Source:
    if where == "flights":
        return training_service.flight(db, _survey(source_id, db))
    source = training_orthophotos.find(source_id)
    if source is None:
        raise HTTPException(404, "Orthophoto not found")
    return source


def _set(name: str, source: Source = Depends(_source)) -> Path:
    folder = training_service.find(source.root, name)
    if folder is None:
        raise HTTPException(404, "There is no such set of training images")
    return folder


# ── what can be cut ──────────────────────────────────────────────────────────


@router.get("/flights", response_model=list[schemas.TrainingFlightOut])
def list_flights(db: Session = Depends(get_db)):
    """The flights with a map to cut, the newest first."""
    return [{"id": s.id, "name": s.name, "field_name": s.field.name if s.field else None, "survey_date": s.survey_date}
            for s in db.query(models.Survey).order_by(models.Survey.created_at.desc()) if training_service.flight(db, s).maps]


@router.get("/orthophotos", response_model=list[schemas.TrainingOrthophotoOut])
def list_orthophotos():
    """The orthophotos added from a disk, the newest first."""
    return training_orthophotos.listing()


@router.post("/uploads", response_model=schemas.TrainingUploadOut, status_code=201)
def begin_upload(payload: schemas.TrainingUploadIn):
    """Adds an orthophoto from a disk, or a band or index of one that is there:
    say its name and size, send it in pieces, finish."""
    try:
        return {"received": 0, "upload_id": training_orthophotos.begin(
            payload.filename, payload.size_bytes, payload.belongs_to, payload.layer)}
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/uploads/{upload_id}", response_model=schemas.TrainingUploadOut)
def add_piece(upload_id: str, offset: int, file: UploadFile):
    """The piece of the file that starts at `offset`. `received` says where the next one starts."""
    try:
        return {"upload_id": upload_id, "received": training_orthophotos.add_piece(upload_id, offset, file.file)}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/uploads/{upload_id}/finish", response_model=schemas.TrainingOrthophotoOut, status_code=201)
def finish_upload(upload_id: str):
    """Returns the orthophoto the file is, or belongs to."""
    try:
        name = training_orthophotos.finish(upload_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    return next(o for o in training_orthophotos.listing() if o["id"] == name)


@router.delete("/uploads/{upload_id}", status_code=204)
def cancel_upload(upload_id: str):
    training_orthophotos.cancel(upload_id)


@router.delete("/orthophotos/{source_id}", response_model=schemas.TrainingDeletedOut)
def delete_orthophoto(source_id: str, db: Session = Depends(get_db)):
    """Deletes AgroTwin's copy, its bands and indices, and the images cut from them.
    Files somebody added to its folder stay."""
    try:
        return {"deleted": source_id, "files_left": training_orthophotos.delete(_source("orthophotos", source_id, db))}
    except TrainingProblem as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:  # Windows does not delete a file somebody is reading
        raise HTTPException(409, IN_USE) from exc


@router.delete("/orthophotos/{source_id}/layers/{layer}", status_code=204)
def delete_layer(source_id: str, layer: str, db: Session = Depends(get_db)):
    """Takes a band or an index away from an added orthophoto. The images cut from it stay."""
    try:
        training_orthophotos.delete_layer(_source("orthophotos", source_id, db), layer)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TrainingProblem as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(409, IN_USE) from exc


# ── one flight or orthophoto ─────────────────────────────────────────────────


@router.get("/{where}/{source_id}", response_model=schemas.TrainingSourceOut)
def get_source(source: Source = Depends(_source)):
    """Its maps, and the sets made from them."""
    return {"maps": training_service.maps(source), "sets": training_service.sets(source.root),
            "has_outline": source.outline() is not None}


@router.get("/{where}/{source_id}/job", response_model=schemas.ProcessingJobOut | None)
def get_job(where: Where, source_id: str, db: Session = Depends(get_db)):
    """Its latest job; a flight's can also be the making of its map."""
    if where == "flights":
        job = processing_service.latest_job(_survey(source_id, db))
    else:
        job = training_orthophotos.job(source_id)
    return processing_service.job_to_dict(job) if job else None


@router.post("/{where}/{source_id}/estimate", response_model=schemas.TrainingEstimateOut)
def estimate_images(payload: schemas.TrainingOptions, source: Source = Depends(_source), db: Session = Depends(get_db)):
    """About how many images these settings make, and in which folders. Writes nothing."""
    options = Options(**payload.model_dump())
    try:
        maps, outline = training_service.check(source, options)
        db.close()  # the first look at a big map takes seconds
        return training_service.estimate(source, maps, outline, options)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/{where}/{source_id}/sets", response_model=schemas.ProcessingJobOut, status_code=202)
def make_set(where: Where, payload: schemas.TrainingOptions, source: Source = Depends(_source),
             db: Session = Depends(get_db)):
    """Queues new images: a set for each layer and file type. The orthophoto and earlier sets are not changed."""
    options = Options(**payload.model_dump())
    try:
        training_service.check(source, options)  # says now what is wrong, not after the wait
        if where == "flights":
            job = job_runner.enqueue(db, _survey(source.about["survey_id"], db), processing_service.TRAINING_STEPS,
                                     functools.partial(processing_service.run_training_job, options=options))
        else:
            job = training_orthophotos.start(source, options)
    except TrainingProblem as exc:
        raise HTTPException(422, str(exc)) from exc
    except (job_runner.JobAlreadyRunning, training_orthophotos.AlreadyRunning) as exc:
        raise HTTPException(409, BUSY) from exc
    return processing_service.job_to_dict(job)


# ── a set of images ──────────────────────────────────────────────────────────


@router.get("/{where}/{source_id}/sets/{name}/download")
def download_set(together: bool = False, folder: Path = Depends(_set), db: Session = Depends(get_db)):
    """The set in one ZIP, made while it is sent. `together`: with the sets that
    have the same images of the other maps, a folder for each."""
    from app.services.zip_stream import ZipStream

    name, folders = folder.name, [folder]
    if together:
        group, folders = training_service.together(folder.parent, folder.name)
        name = f"{group}_all"
    archive = ZipStream(training_service.archive_files(folders), hold_open=False)
    db.close()  # sending can take minutes: no database connection stays taken through it
    return StreamingResponse(archive, media_type="application/zip", headers={
        "Content-Length": str(archive.size),
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(f'{name}.zip')}"})


@router.get("/{where}/{source_id}/sets/{name}/images/{file}")
def get_image(file: str, small: bool = False, folder: Path = Depends(_set)):
    """One image of the set; `small`: a thumbnail of it."""
    path = training_service.image(folder, file)
    if path is None:
        raise HTTPException(404, "The set has no such image")
    if small:
        return Response(training_service.thumbnail(folder, path), media_type="image/webp",
                        headers={"Cache-Control": "private, max-age=86400"})
    return FileResponse(path, media_type=MEDIA_TYPES[path.suffix])


@router.delete("/{where}/{source_id}/sets/{name}", response_model=schemas.TrainingDeletedOut)
def delete_set(folder: Path = Depends(_set)):
    """Deletes the set's images. Files somebody added to its folder stay."""
    try:
        return {"deleted": folder.name, "files_left": training_service.delete(folder)}
    except OSError as exc:
        raise HTTPException(409, IN_USE) from exc
