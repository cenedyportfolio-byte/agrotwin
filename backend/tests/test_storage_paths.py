"""Stored file paths must resolve on any machine and OS the project is moved
to: Windows paths on Linux and the other way round, the old "agrotwin" folder
name, and raw DJI frames kept outside the project. Map tiles, 3D models and
splats resolve in the field-files folder, also when stored under
frontend/public where an older version kept them, and are moved out of there
once (without losing a newer copy).

A file Windows does not let go of for a moment is renamed all the same.

Run (from backend/):  python -m tests.test_storage_paths
"""

import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models  # noqa: E402
from app.config import settings  # noqa: E402
from app.services import storage_service as st  # noqa: E402


def _touch(p: Path) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    return p


def run_checks(tmp: Path):
    project = tmp / "argoTwinv2"
    raw = tmp / "flights"
    tif = _touch(project / "data" / "surveys" / "s1" / "outputs" / "ortho.tif")
    tiles = _touch(project / "frontend" / "public" / "tiles" / "s1" / "orthomosaic" / "tilemeta.json")
    jpg = _touch(raw / "DJI_202606031411_012_Field" / "DJI_0001_D.JPG")

    saved = st.AGROTWIN_ROOT, settings.raw_data_root, settings.field_files_dir
    st.AGROTWIN_ROOT, settings.raw_data_root = project, raw
    settings.field_files_dir = project / "data" / "field-files"
    moved = _touch(settings.field_files_dir / "tiles" / "s2" / "orthomosaic" / "tilemeta.json")
    try:
        # written on Windows, read here
        assert st.resolve_path(r"D:\argoTwinv2\data\surveys\s1\outputs\ortho.tif") == tif
        # the old Linux mount and project folder name
        assert st.resolve_path("/media/cdev/Personal1/Development/Agro/agrotwin/frontend/public/tiles/s1/orthomosaic/tilemeta.json") == tiles
        # raw frames: under the old survey drive, in the project's Data folder, or anywhere else
        assert st.resolve_path("/media/cdev/Personal1/Development/Agro/DJI_202606031411_012_Field/DJI_0001_D.JPG") == jpg
        assert st.resolve_path(r"D:\argoTwinv2\Data\DJI_202606031411_012_Field\DJI_0001_D.JPG") == jpg
        assert st.resolve_path(r"E:\flights\DJI_202606031411_012_Field\DJI_0001_D.JPG") == jpg
        # nothing to re-root onto: left as stored
        assert st.resolve_path("/elsewhere/unknown.tif") == Path("/elsewhere/unknown.tif")
        # map files: stored where an older version made them, now in field-files
        assert st.resolve_path("/media/cdev/x/argoTwinv2/frontend/public/tiles/s2/orthomosaic/tilemeta.json") == moved
        assert st.resolve_path(r"D:\argoTwinv2\data\field-files\tiles\s2\orthomosaic\tilemeta.json") == moved
        # ...or not moved yet: still found in public
        assert st.resolve_path("/media/cdev/x/argoTwinv2/frontend/public/tiles/s1/orthomosaic/tilemeta.json") == tiles
        # the viewer's URL for an asset in field-files
        asset = models.SurveyAsset(id="a1", survey_id="s2", file_path=str(moved.parent))
        assert asset.public_url == "/tiles/s2/orthomosaic", asset.public_url
    finally:
        st.AGROTWIN_ROOT, settings.raw_data_root, settings.field_files_dir = saved


def check_move(tmp: Path):
    project = tmp / "argoTwinv2"
    public = project / "frontend" / "public"
    old_tile = _touch(public / "tiles" / "s1" / "orthomosaic" / "18" / "1" / "2.webp")
    old_model = _touch(public / "models" / "s1" / "odm-model" / "tileset.json")
    # s2 is in both: its old-only file moves, the newer field-files copy is kept
    _touch(public / "tiles" / "s2" / "ndvi" / "old.webp")
    (public / "tiles" / "s2" / "ndvi" / "same.webp").write_bytes(b"old")
    cesium = _touch(public / "cesium" / "Cesium.js")

    saved = st.AGROTWIN_ROOT, settings.field_files_dir
    st.AGROTWIN_ROOT, settings.field_files_dir = project, tmp / "data" / "field-files"
    ff = settings.field_files_dir
    (ff / "tiles" / "s2" / "ndvi").mkdir(parents=True)
    (ff / "tiles" / "s2" / "ndvi" / "same.webp").write_bytes(b"new")
    try:
        said = []
        assert st.move_old_field_files(said.append) == 3, said
        assert (ff / "tiles" / "s1" / "orthomosaic" / "18" / "1" / "2.webp").exists()
        assert (ff / "models" / "s1" / "odm-model" / "tileset.json").exists()
        assert (ff / "tiles" / "s2" / "ndvi" / "old.webp").exists()
        assert (ff / "tiles" / "s2" / "ndvi" / "same.webp").read_bytes() == b"new"
        assert not old_tile.exists() and not old_model.exists()
        assert not (public / "tiles").exists() and not (public / "models").exists()  # emptied folders go
        assert cesium.exists()  # the rest of public/ stays
        assert len(said) == 2 and "3 flights" in said[0], said
        assert st.move_old_field_files(said.append) == 0 and len(said) == 2  # once: quiet after
    finally:
        st.AGROTWIN_ROOT, settings.field_files_dir = saved


def check_rename(tmp: Path):
    """Windows refuses to rename what another program has open: it is tried again there for a moment."""
    real, refusals = (st.sys, st.os.replace, st.PAUSES_S), [0]

    def replace(source, target):
        if refusals[0]:
            refusals[0] -= 1
            raise PermissionError(13, "in use")
        real[1](source, target)

    st.os.replace, st.PAUSES_S = replace, (0.01, 0.01, 0.01)
    try:
        for system, refused, works in (("win32", 0, True), ("win32", 3, True), ("win32", 4, False), ("linux", 1, False)):
            st.sys, refusals[0] = SimpleNamespace(platform=system), refused
            new, old = tmp / "new", tmp / "old"
            new.mkdir()
            (new / "a.txt").write_text("a")
            try:
                st.move(new, old)
                done = True
            except PermissionError:
                done = False
            assert done == works == old.exists() == (not new.exists()), (system, refused)
            shutil.rmtree(old if works else new)
            refusals[0] = refused
            try:
                st.write_atomic(tmp / "label.json", system.encode())
            except PermissionError:
                assert not works and not (tmp / "label.json").exists()
            assert [p.name for p in tmp.iterdir()] == ["label.json"] * works  # nothing half-made is left
            (tmp / "label.json").unlink(missing_ok=True)
    finally:
        st.sys, st.os.replace, st.PAUSES_S = real


def main():
    with tempfile.TemporaryDirectory() as d:
        run_checks(Path(d))
    with tempfile.TemporaryDirectory() as d:
        check_rename(Path(d))
    with tempfile.TemporaryDirectory() as d:
        check_move(Path(d))
    print("storage paths: all checks passed")


if __name__ == "__main__":
    main()
