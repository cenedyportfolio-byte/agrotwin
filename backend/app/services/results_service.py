"""Where a flight's maps are kept: a folder people can find by its name,

    data/results/<date>_<user>_<number>_<flight name>/
    data/results/2026-06-03_rahman_001_100ft/

- date: the day it was flown (from the photos);
- user: who added the flight (Survey.user_name), else the farm's owner;
- number: 001, 002, … that user's flights of that day, in the order they were
  processed;
- flight name: as typed, with characters that file names or a terminal cannot
  take replaced by "-".

The folder is made when the flight's first job starts and its name is stored
(Survey.results_folder), so renaming the flight, its field or the user later
never moves files. Flights from before this keep surveys/<id>/outputs/, where
their maps are. The photos and OpenDroneMap's working files stay under
surveys/<id>/ for every flight.
"""

from __future__ import annotations

import logging
import re
import shutil
import string
import threading
import unicodedata
from pathlib import Path

from sqlalchemy.orm import Session

from app import models
from app.config import settings

log = logging.getLogger(__name__)

# the quick and the detailed queue work at the same time: one takes a number at a time
_lock = threading.Lock()
# "_" separates the folder name's parts; the rest is refused by Windows and
# exFAT drives, or needs quoting in a terminal
_REPLACED = set(string.punctuation) - set("-_.+")


def name_part(text: str | None, max_bytes: int) -> str:
    """`text` as part of a folder name: "100 ft / June" -> "100-ft-June"."""
    text = unicodedata.normalize("NFC", text or "")
    text = "".join("-" if c in _REPLACED or c.isspace() or not c.isprintable() else c for c in text)
    text = re.sub(r"-{2,}", "-", text)
    # by bytes: a file name's limit is 255 bytes, and a Bengali letter takes three
    return text.encode()[:max_bytes].decode(errors="ignore").strip("-_. ")


def _user(survey: models.Survey) -> str:
    owner = survey.field.farm.owner if survey.field and survey.field.farm else None
    name = survey.user_name or (display_name(owner) if owner else None)
    return name_part(name, 40).replace("_", "-") or "unknown"


def display_name(user: models.User) -> str:
    return (user.name or "").strip() or user.email.split("@")[0]


def _date(survey: models.Survey) -> str:
    # the photos (thousands of rows) are only looked at when the flight has no date of its own
    when = (survey.survey_date or min((img.captured_at for img in survey.images if img.captured_at), default=None)
            or survey.created_at or models._now())
    return when.strftime("%Y-%m-%d")


def label(survey: models.Survey) -> str:
    """The flight in the name of a file people download: its results folder's
    name, or "<date>_<flight name>" for a flight from before those folders."""
    return survey.results_folder or f"{_date(survey)}_{name_part(survey.name, 80) or survey.id}"


def outputs_dir(survey: models.Survey) -> Path:
    """The folder of the flight's maps (it may not exist yet)."""
    if survey.results_folder:
        return settings.results_dir / survey.results_folder
    return settings.surveys_dir / survey.id / "outputs"


def outputs_dir_of(survey_id: str) -> Path:
    """outputs_dir for code that only has the flight's id."""
    from app.database import SessionLocal

    with SessionLocal() as db:
        survey = db.get(models.Survey, survey_id)
        return outputs_dir(survey) if survey else settings.surveys_dir / survey_id / "outputs"


def ensure_folder(db: Session, survey: models.Survey) -> Path:
    """Gives the flight its results folder the first time (and commits its
    name). A flight that already has maps in surveys/<id>/outputs/ keeps them there."""
    folder = outputs_dir(survey)
    if survey.results_folder or (folder.is_dir() and any(folder.iterdir())):
        return folder

    prefix = f"{_date(survey)}_{_user(survey)}_"
    flight = name_part(survey.name, 80) or survey.id
    with _lock:
        # on disk and in the database: a folder moved away does not free its number
        names = [p.name for p in settings.results_dir.iterdir()] + [
            name for (name,) in db.query(models.Survey.results_folder)
            .filter(models.Survey.results_folder.startswith(prefix, autoescape=True))]
        number = re.compile(re.escape(prefix) + r"(\d+)_")
        n = max((int(m.group(1)) for name in names if (m := number.match(name))), default=0) + 1
        while True:
            folder = settings.results_dir / f"{prefix}{n:03d}_{flight}"
            try:
                folder.mkdir()
                break
            except FileExistsError:  # another process took it just now
                n += 1
        survey.results_folder = folder.name
        db.commit()
    log.info("survey %s: results in %s", survey.id, folder)
    return folder


def delete_folder(survey: models.Survey) -> None:
    if survey.results_folder:
        shutil.rmtree(settings.results_dir / survey.results_folder, ignore_errors=True)
