"""The viewer's Quick / Detailed switch: the photo map keeps the quick map's
tiles beside the detailed map's (their own folder and asset), builds them once
and again only when the quick map is redone, moves them out of the shared
folder of an older version, and every other layer keeps only its best source.

Run (from backend/):  python -m tests.test_quick_tiles
"""

import os
import sys
import tempfile
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-quick-tiles-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from app import models  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.services import tile_service  # noqa: E402

init_db()
QUICK, ODM = "direct_georeferencing", "photogrammetry_odm"


def _survey(db):
    farm = models.Farm(name="f")
    db.add(farm)
    db.flush()
    field = models.Field(farm_id=farm.id, name="North 40", center_lat=36.0, center_lon=-85.0)
    db.add(field)
    db.flush()
    survey = models.Survey(field_id=field.id, name="June")
    db.add(survey)
    db.commit()
    return survey


def _raster(db, survey, layer: str, source: str, name: str) -> models.SurveyAsset:
    import rasterio
    from rasterio.transform import from_origin

    path = settings.surveys_dir / survey.id / "outputs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", width=64, height=64, count=3, dtype="uint8", crs="EPSG:32616",
                       transform=from_origin(627500.0, 3995800.0, 0.5, 0.5)) as ds:
        ds.write(np.full((3, 64, 64), 120, np.uint8))
    asset = models.SurveyAsset(survey_id=survey.id, asset_type=layer, format="tif", source=source, file_path=str(path))
    db.add(asset)
    db.commit()
    db.refresh(survey)
    return asset


def _tiles(db, survey, layer: str) -> dict[str, Path]:
    db.refresh(survey)
    return {a.source: a.path for a in survey.assets if a.asset_type == layer and a.format == "xyz"}


def _folder(survey, name: str) -> Path:
    return settings.field_files_dir / "tiles" / survey.id / name


def check_quick_then_detailed(db):
    survey = _survey(db)
    _raster(db, survey, "orthomosaic", QUICK, "orthomosaic_quick.tif")
    tile_service.build_survey_tiles(db, survey, ("orthomosaic",))
    assert _tiles(db, survey, "orthomosaic") == {QUICK: _folder(survey, "orthomosaic-quick")}

    # the detailed map arrives: both kept, each in its own folder
    _raster(db, survey, "orthomosaic", ODM, "orthomosaic_odm.tif")
    quick_meta = _folder(survey, "orthomosaic-quick") / "tilemeta.json"
    made = quick_meta.stat().st_mtime
    time.sleep(0.05)
    tile_service.build_survey_tiles(db, survey, ("orthomosaic",))
    assert _tiles(db, survey, "orthomosaic") == {QUICK: _folder(survey, "orthomosaic-quick"), ODM: _folder(survey, "orthomosaic")}
    assert quick_meta.stat().st_mtime == made, "the quick tiles were current: not built again"
    assert (_folder(survey, "orthomosaic") / "tilemeta.json").exists()

    # the quick map redone (its raster newer): its tiles are built again, the detailed ones stay
    time.sleep(0.05)
    os.utime(settings.surveys_dir / survey.id / "outputs" / "orthomosaic_quick.tif")
    tile_service.build_survey_tiles(db, survey, ("orthomosaic",))
    assert quick_meta.stat().st_mtime > made
    assert set(_tiles(db, survey, "orthomosaic")) == {QUICK, ODM}


def check_older_layout(db):
    """An older version tiled the quick map into the shared folder, which the
    detailed map's tiles overwrite: it is made again in its own."""
    survey = _survey(db)
    quick_tif = _raster(db, survey, "orthomosaic", QUICK, "orthomosaic_quick.tif")
    shared = _folder(survey, "orthomosaic")
    tile_service.build_xyz_tiles(quick_tif.path, shared, "orthomosaic")
    db.add(models.SurveyAsset(survey_id=survey.id, asset_type="orthomosaic", format="xyz", source=QUICK, file_path=str(shared)))
    db.commit()
    _raster(db, survey, "orthomosaic", ODM, "orthomosaic_odm.tif")
    tile_service.build_survey_tiles(db, survey, ("orthomosaic",))
    assert _tiles(db, survey, "orthomosaic") == {QUICK: _folder(survey, "orthomosaic-quick"), ODM: shared}

    # a quick-only flight from before: its tiles move to their own folder, the old one goes
    survey = _survey(db)
    quick_tif = _raster(db, survey, "orthomosaic", QUICK, "orthomosaic_quick.tif")
    shared = _folder(survey, "orthomosaic")
    tile_service.build_xyz_tiles(quick_tif.path, shared, "orthomosaic")
    db.add(models.SurveyAsset(survey_id=survey.id, asset_type="orthomosaic", format="xyz", source=QUICK, file_path=str(shared)))
    db.commit()
    tile_service.build_survey_tiles(db, survey, ("orthomosaic",))
    assert _tiles(db, survey, "orthomosaic") == {QUICK: _folder(survey, "orthomosaic-quick")}
    assert not shared.exists()


def check_other_layers_keep_one(db):
    survey = _survey(db)
    _raster(db, survey, "dsm", QUICK, "dsm_quick.tif")
    tile_service.build_survey_tiles(db, survey, ("dsm",))
    _raster(db, survey, "dsm", ODM, "dsm_odm.tif")
    tile_service.build_survey_tiles(db, survey, ("dsm",))
    assert _tiles(db, survey, "dsm") == {ODM: _folder(survey, "dsm")}
    assert not _folder(survey, "dsm-quick").exists()


def main():
    db = SessionLocal()
    try:
        check_quick_then_detailed(db)
        check_older_layout(db)
        check_other_layers_keep_one(db)
    finally:
        db.close()
    print("quick tiles: all checks passed")


if __name__ == "__main__":
    main()
