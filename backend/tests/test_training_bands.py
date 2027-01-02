"""Training OP: the RGB map, the bands and the vegetation indices of a field are
cut on the same squares (training_service, band_tiles). The field here is made
up of plants at known places, so what each picture must show is known:
- all folders have the same pictures under the same names, on the same ground,
  also on a map turned onto surveyed points
- a coarser map is enlarged, one with the RGB map's pixels is read as it is
- a square that is too empty in one map is left out of all of them
- a map cut later gets the pictures that are there: labels made on them fit
- the bands keep their scale factors, and a map that lies off is noticed
- bands and indices can be added to an orthophoto from somebody's disk

Run (from backend/):  python -m tests.test_training_bands
"""

import io
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from dataclasses import replace
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="agrotwin-training-bands-test-"))
os.environ["AGROTWIN_DATA_DIR"] = str(_TMP / "data")
os.environ["AGROTWIN_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["AGROTWIN_EXTERNAL_DATA"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from rasterio import Affine  # noqa: E402
from rasterio.enums import ColorInterp  # noqa: E402
from rasterio.warp import transform  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402

from app import auth, models  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import band_tiles, crop_service, results_service, training_orthophotos, training_service  # noqa: E402
from app.services.training_service import Options, TrainingProblem  # noqa: E402

init_db()

UTM = "EPSG:32616"
E0, N0 = 627_500.0, 3_995_600.0
WIDE, HIGH = 24.0, 20.0  # metres
FINE, COARSE = 0.02, 0.03  # pixel sizes of the RGB map and of the others, as 1.0 and 1.5 cm in a real flight
rng = np.random.default_rng(5)
NEAREST = cKDTree(np.column_stack([rng.uniform(0, WIDE, 700), rng.uniform(0, HIGH, 700)]))  # the plants
SOIL_AND_PLANT = {"GREEN": (0.10, 0.06), "RED": (0.16, 0.04), "RED_EDGE": (0.20, 0.34), "NIR": (0.24, 0.55)}
SCALE = {"GREEN": 2e-6, "RED": 3e-6, "RED_EDGE": 7e-6, "NIR": 9e-6}  # of a band's numbers, as in AgroTwin's band maps
BANDS, INDICES = tuple(SOIL_AND_PLANT), ("NDVI", "NDRE", "GNDVI")
OTHERS = BANDS + INDICES
ASSET = {layer: asset_type for asset_type, layer in crop_service.LAYERS.items()}


def green_share(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """How much of the ground at these places (metres from the map's corner) is plant: 0-1."""
    distance, _ = NEAREST.query(np.column_stack([x.ravel(), y.ravel()]), workers=-1)
    return np.exp(-(distance.reshape(x.shape) ** 2) / (2 * 0.08**2))


def truth(layer: str, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    share = green_share(x, y)
    bands = {name: soil + (plant - soil) * share for name, (soil, plant) in SOIL_AND_PLANT.items()}
    if layer in bands:
        return bands[layer]
    other = {"NDVI": "RED", "NDRE": "RED_EDGE", "GNDVI": "GREEN"}[layer]
    return (bands["NIR"] - bands[other]) / (bands["NIR"] + bands[other])


def centres(width: int, height: int, gsd: float, dx: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    return np.broadcast_arrays((np.arange(width) + 0.5) * gsd + dx, (np.arange(height)[:, None] + 0.5) * gsd)


def write(path: Path, data: np.ndarray, gsd: float, turn: float = 0.0, scale: float = 1.0, crs=UTM, corner=(0.0, 0.0),
          **extra) -> Path:
    tf = Affine.translation(E0, N0) * Affine.rotation(turn) * Affine.translation(*corner) * Affine.scale(gsd, -gsd)
    with rasterio.open(path, "w", driver="GTiff", width=data.shape[2], height=data.shape[1], count=len(data), dtype=data.dtype,
                       crs=crs, transform=tf, **extra) as dst:
        if len(data) == 4:
            dst.colorinterp = (*dst.colorinterp[:3], ColorInterp.alpha)
        dst.scales = (scale,) * len(data)
        dst.write(data)
    return path


SHARES: dict = {}


def rgb_map(path: Path, turn: float = 0.0, **extra) -> Path:
    w, h = round(WIDE / FINE), round(HIGH / FINE)
    share = SHARES.setdefault("rgb", green_share(*centres(w, h, FINE)))
    colours = [soil + (plant - soil) * share for soil, plant in ((190, 40), (150, 120), (110, 30))]
    data = np.stack([*colours, np.full_like(share, 255)]).round().astype(np.uint8)
    data[:, :, :60] = 0  # no photo there
    return write(path, data, FINE, turn, photometric="RGB", **extra)


def other_map(layer: str, path: Path, turn: float = 0.0, off: float = 0.0, hole: float = WIDE, **extra) -> Path:
    """A band or an index. `off`: metres its plants are moved aside. `hole`: empty from there on."""
    w, h = round(WIDE / COARSE), round(HIGH / COARSE)
    x, y = centres(w, h, COARSE, off)
    values = SHARES[layer] if (known := layer in SHARES and not off) else truth(layer, x, y)
    if not known and not off:
        SHARES[layer] = values
    if layer in BANDS:
        data = (values / SCALE[layer]).round().astype(np.uint16)[None]
        data[:, x >= hole] = 0
        return write(path, data, COARSE, turn, SCALE[layer], nodata=0, **extra)
    data = values.astype(np.float32)[None]
    data[:, x >= hole] = np.nan
    return write(path, data, COARSE, turn, nodata=np.nan, **extra)


def flight(db, name: str, turn: float = 0.0, off: dict | None = None, hole: dict | None = None) -> models.Survey:
    farm = models.Farm(name="f")
    db.add(farm)
    db.flush()
    field = models.Field(farm_id=farm.id, name="North 40")
    db.add(field)
    db.flush()
    survey = models.Survey(field_id=field.id, name=name, user_name="Tess")
    db.add(survey)
    db.flush()
    for i, (x, y) in enumerate([(5, 5), (19, 5), (19, 15), (5, 15), (12, 9)]):
        (lon,), (lat,) = transform(UTM, "EPSG:4326", [E0 + x], [N0 - y])
        db.add(models.SurveyImage(survey_id=survey.id, filename=f"{i}.JPG", file_path=f"/x/{i}.JPG", lat=lat, lon=lon))
    db.commit()
    db.refresh(survey)
    out = results_service.ensure_folder(db, survey)
    found = {"RGB": rgb_map(out / "orthomosaic_odm.tif", turn)}
    for layer in OTHERS:
        found[layer] = other_map(layer, out / f"{ASSET[layer]}.tif", turn, (off or {}).get(layer, 0), (hole or {}).get(layer, WIDE))
    heights = np.full((1, 100, 120), 7, np.float32)
    found["DSM"] = write(out / "dsm.tif", heights, 0.2, turn, nodata=-9999)
    for layer, path in found.items():
        db.add(models.SurveyAsset(survey_id=survey.id, asset_type=ASSET[layer], format="tif", file_path=str(path),
                                  source="photogrammetry_gpu" if layer in OTHERS else "photogrammetry_odm"))
    db.commit()
    db.refresh(survey)
    return survey


def make(db, survey, options) -> dict[str, Path]:
    """The folders by their name, without the flight's name they all begin with."""
    source = training_service.flight(db, survey)
    assert source.crop == survey.field.crop_type == "soybean"  # the typed search says it to the AI
    said = training_service.estimate(source, *training_service.check(source, options), options)
    names = training_service.make(source, options)
    assert names == said["folders"]
    folders = {name.removeprefix(f"{survey.results_folder}_"): source.root / name for name in names}
    images = {info(path)["images"] for path in folders.values()}
    assert len(images) == 1 and abs(said["images"] - images.pop()) <= 1
    return folders


def info(folder: Path) -> dict:
    return json.loads((folder / "dataset.json").read_text())


def rows(folder: Path) -> list[list[str]]:
    """Its table without the files' endings."""
    lines = (folder / "tiles.csv").read_text().splitlines()
    return [[Path(cells[0]).stem, *cells[1:]] for cells in (line.split(",") for line in lines[1:])]


def stems(folder: Path) -> list[str]:
    return sorted(p.stem for p in (folder / "images").iterdir())


def test_same_squares(db):
    everything = ("RGB", *OTHERS)
    for turn in (0.0, 3.0):
        survey = flight(db, f"same {turn}", turn)
        maps = results_service.outputs_dir(survey)
        before = {p.name: p.read_bytes() for p in maps.glob("*.tif")}
        folders = make(db, survey, Options(also=OTHERS, tile_px=256, overlap_percent=50))
        assert list(folders) == ["RGB", "TIF", *(f"{layer}{end}" for layer in OTHERS for end in ("", "_TIF"))]
        tif = {layer: folders["TIF" if layer == "RGB" else f"{layer}_TIF"] for layer in everything}
        jpg = {layer: folders[layer] for layer in everything}

        # the same pictures in every folder
        names = stems(jpg["RGB"])
        assert len(names) > 8 and {n.rsplit("_r", 1)[0] for n in names} == {survey.results_folder}
        for folder in folders.values():
            assert stems(folder) == names and rows(folder) == rows(jpg["RGB"])

        # each shows the plants where they are, to a small part of a pixel
        to_field = ~(Affine.translation(E0, N0) * Affine.rotation(turn) * Affine.scale(1, -1))
        for name in names[::4]:
            pictures = {}
            for layer in everything:
                with rasterio.open(tif[layer] / "images" / f"{name}.tif") as src:
                    pictures[layer] = src.read(masked=True)
                    assert src.shape == (256, 256) and src.crs == UTM
                    where = src.transform if layer == "RGB" else where
                    assert src.transform == where
                    if layer in BANDS:
                        assert src.scales == (SCALE[layer],) and src.nodata == 0
            columns, lines = np.meshgrid(np.arange(256) + 0.5, np.arange(256) + 0.5)
            x, y = to_field * (where * (columns, lines))
            for layer in OTHERS:
                shown = pictures[layer][0].astype(float) * SCALE.get(layer, 1)
                deep = ~np.ma.getmaskarray(pictures[layer])[0]
                error = np.abs(shown.filled(0) - truth(layer, x, y))[deep]
                size = np.ptp(truth(layer, x, y))  # half a pixel aside would be 0.075 of it at a plant's edge
                assert deep.any() and np.percentile(error, 99) < 0.02 * size, (layer, np.percentile(error, 99) / size)
            nir, red = (pictures[b][0].astype(float) * SCALE[b] for b in ("NIR", "RED"))
            assert np.ma.max(np.abs((nir - red) / (nir + red) - pictures["NDVI"][0])) < 0.02

        # what the page says about them
        made = training_service.sets(maps / "Training")
        assert [s["name"] for s in made] == [p.name for p in folders.values()] and len({s["group"] for s in made}) == 1
        for s in made:
            rgb = s["options"]["layer"] == "RGB"
            assert abs(s["gsd_cm"] - 2) < 1e-6 and abs(s["map_gsd_cm"] - (2 if rgb else 3)) < 1e-6
            assert s["shift_px"] is None if rgb else s["shift_px"] < 0.3, s
            assert s["rows"] * s["columns"] == s["images"] + s["left_out"]
        assert {p.name: p.read_bytes() for p in maps.glob("*.tif")} == before


def test_pictures(db):
    """Measurements as grey pictures: one stretch for all pictures of a map, black where there is nothing."""
    survey = flight(db, "grey")
    folders = make(db, survey, Options(also=OTHERS, tile_px=256, format="png", area="full", max_empty_percent=100))
    values = make(db, survey, Options(also=OTHERS, tile_px=256, format="tif", area="full", max_empty_percent=100))
    assert list(folders)[:3] == ["PNG", "GREEN_PNG", "RED_PNG"] and list(values)[:3] == ["TIF", "GREEN_TIF", "RED_TIF"]
    for layer in OTHERS:
        black, white = info(folders[f"{layer}_PNG"])["black_white"]
        assert info(values[f"{layer}_TIF"])["black_white"] is None
        for name in stems(values["TIF"])[::9]:
            picture = np.asarray(Image.open(folders[f"{layer}_PNG"] / "images" / f"{name}.png"))
            with rasterio.open(values[f"{layer}_TIF"] / "images" / f"{name}.tif") as src:
                data = src.read(1, masked=True)
            want = np.clip((data.astype(float) - black) / (white - black), 0, 1) * 255
            assert picture.shape == (256, 256) and np.abs(picture - want.filled(0)).max() <= 0.51
    # a plant is dark in red and bright in near infrared, in the same place
    with Image.open(folders["PNG"] / "images" / f"{stems(folders['PNG'])[7]}.png") as rgb:
        assert rgb.mode == "RGB"
        plant = np.asarray(rgb)[..., 0] < 80
    dark, bright = (np.asarray(Image.open(folders[f"{b}_PNG"] / "images" / f"{stems(folders['PNG'])[7]}.png")) for b in ("RED", "NIR"))
    assert plant.sum() > 200 and dark[plant].mean() < 60 < 180 < bright[plant].mean()


def test_one_decision(db):
    """Too empty in one is left out of all: the same number of pictures."""
    survey = flight(db, "hole", hole={"NIR": 15.0, "NDVI": 15.0})
    options = Options(area="full", tile_px=256, format="tif", max_empty_percent=50)
    alone = make(db, survey, options)["TIF"]
    assert make(db, survey, options)["TIF_2"]  # nothing to join: a new number
    both = make(db, survey, replace(options, also=("RED", "NIR")))
    assert list(both) == ["TIF_3", "RED_TIF_3", "NIR_TIF_3"]
    kept = {tuple(r[1:3]) for r in rows(alone)}, {tuple(r[1:3]) for r in rows(both["NIR_TIF_3"])}
    assert kept[1] < kept[0] and all(rows(folder) == rows(both["TIF_3"]) for folder in both.values())
    right = max(int(r[3]) for r in rows(both["TIF_3"]))
    assert right + 128 <= 15.0 / FINE < max(int(r[3]) for r in rows(alone))  # no picture lies more than half in the hole
    # the shares in the table are of what all of them show
    assert {float(r[7]) for r in rows(both["TIF_3"])} != {float(r[7]) for r in rows(alone)}


def test_added_later(db):
    """The RGB pictures are labelled; the bands come later, on the same pictures."""
    survey = flight(db, "later", hole={"NIR": 15.0})
    options = Options(area="full", tile_px=256, format="jpg")
    rgb = make(db, survey, options)["RGB"]
    label = rgb / "labels" / f"{stems(rgb)[-1]}.txt"
    label.parent.mkdir()
    label.write_text("0 0.5 0.5 0.1 0.1")
    source = training_service.flight(db, survey)

    def estimate(options: Options) -> dict:
        return training_service.estimate(source, *training_service.check(source, options), options)

    # RGB once more would be new pictures: the page is told that they are there
    again, later = replace(options, also=("NIR",)), replace(options, layer="NIR", format="both")
    assert (estimate(again)["already"], estimate(again)["joins"]) == ([rgb.name], None)
    assert estimate(again)["folders"] == [f"{rgb.name}_2", f"{survey.results_folder}_NIR_2"]
    assert not estimate(replace(again, tile_px=512))["already"]
    # one at a time, as well as together; also where the band has nothing
    said = estimate(later)
    assert said["joins"] == rgb.name and said["images"] == len(stems(rgb)) and not said["already"]
    nir = make(db, survey, later)
    more = make(db, survey, replace(options, layer="RED", also=("NDVI",)))
    assert list(nir) == ["NIR", "NIR_TIF"] and list(more) == ["RED", "NDVI"]
    for folder in (*nir.values(), *more.values()):
        assert stems(folder) == stems(rgb) and (folder / "images" / f"{label.stem}.{'tif' if 'TIF' in folder.name else 'jpg'}").exists()
    assert not np.asarray(Image.open(nir["NIR"] / "images" / f"{label.stem}.jpg")).any()  # nothing there: black
    group, folders = training_service.together(rgb.parent, nir["NIR"].name)
    assert group == survey.results_folder and folders == [rgb, more["RED"], nir["NIR"], nir["NIR_TIF"], more["NDVI"]]
    # other settings are other squares, and get another number
    assert list(make(db, survey, replace(options, layer="GREEN", tile_px=512))) == ["GREEN_2"]
    assert label.exists()
    # the page counts what is there: a picture somebody deleted is missed
    count = len(stems(rgb))
    (rgb / "images" / f"{label.stem}.jpg").unlink()
    listed = {s["name"]: s["images"] for s in training_service.sets(rgb.parent)}
    assert (listed[rgb.name], listed[nir["NIR"].name]) == (count - 1, count)


def test_off(db):
    """A map that does not lie on the RGB map is cut, but it is said."""
    survey = flight(db, "off", off={"RED": 0.12})
    options = Options(also=("RED", "NIR"), tile_px=256, format="tif")
    folders = make(db, survey, replace(options, overlap_percent=50))
    assert abs(info(folders["RED_TIF"])["shift_px"] - 6) < 0.3 and info(folders["NIR_TIF"])["shift_px"] < 0.3
    assert info(make(db, survey, replace(options, tile_px=600))["RED_TIF_2"])["shift_px"] is None  # too few pictures to say


def test_heights(db):
    """Heights are cut in their own pixels, as a group of their own."""
    survey = flight(db, "heights")
    about = {m["layer"]: m["grid"] for m in training_service.maps(training_service.flight(db, survey))}
    assert about == {"RGB": "RGB", **dict.fromkeys(OTHERS, "RGB"), "DSM": "DSM"}
    crops = []  # what the AI that looks for weeds is told
    for survey.field.crop_type in ("other", "soybean"):
        crops.append(training_service.flight(db, survey).crop)
    assert crops == [None, "soybean"]
    options = Options(layer="DSM", tile_px=64, area="full")
    folders = make(db, survey, options)
    assert list(folders) == ["DSM", "DSM_TIF"] and info(folders["DSM"])["group"] == f"{survey.results_folder}_DSM"
    assert abs(info(folders["DSM"])["gsd_cm"] - 20) < 1e-6
    for bad in (replace(options, also=("NIR",)), Options(also=("DSM",)), Options(also=("SAVI",))):
        try:
            make(db, survey, bad)
            raise AssertionError(f"{bad} was made")
        except TrainingProblem:
            pass


def test_kinds_of_files():
    """What is empty in a band file, however the file says so."""
    grid = band_tiles.Grid(rasterio.crs.CRS.from_string(UTM), Affine.translation(E0, N0) * Affine.scale(FINE, -FINE), 600, 600)
    data = rng.integers(1000, 60000, (1, 400, 400), dtype=np.uint16)
    data[:, :, :100] = 0
    here, share = data[0] > 0, data.astype(np.float32) / 60000
    empty = np.where(here, share, np.nan).astype(np.float32)
    files = {
        "nodata": write(_TMP / "nodata.tif", data, COARSE, nodata=0),
        "nan": write(_TMP / "nan.tif", empty, COARSE, nodata=np.nan),
        "nan, unsaid": write(_TMP / "unsaid.tif", empty, COARSE),
        "-10000": write(_TMP / "minus.tif", np.where(here, share, -10000).astype(np.float32), COARSE, nodata=-10000),
    }
    files["transparency"] = _TMP / "alpha.tif"
    profile = {"driver": "GTiff", "width": 400, "height": 400, "count": 1, "dtype": "uint16", "crs": UTM,
               "transform": Affine.translation(E0, N0) * Affine.scale(COARSE, -COARSE)}
    with rasterio.open(files["transparency"], "w", **{**profile, "count": 2}) as dst:
        dst.colorinterp = (ColorInterp.gray, ColorInterp.alpha)
        dst.write(np.stack([data[0], np.where(here, 65535, 0)]).astype(np.uint16))
    files["mask"] = _TMP / "mask.tif"
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(files["mask"], "w", **profile) as dst:
        dst.write(np.where(here, data, 777).astype(np.uint16))
        dst.write_mask(here)
    for kind, path in files.items():
        for rough in (False, True):
            with band_tiles.on_grid(path, grid, rough) as src:
                seen, sure = training_service.where_seen(src, src.read())
                assert src.shape == (600, 600) and sure and not seen[:, :147].any() and seen[:, 153:].all(), (kind, rough)
    # a file that says nothing: 0 is a value like others, and outside the file there is nothing
    bare = write(_TMP / "bare.tif", data[:, :200], COARSE)
    with band_tiles.on_grid(bare, grid) as src:
        seen, sure = training_service.where_seen(src, src.read())
        assert sure and seen[:299].all() and not seen[301:].any()


def test_rgb_index(db):
    """An index made from the RGB map has its pixels: they are copied, not enlarged."""
    here = _TMP / "exg"
    here.mkdir()
    whole = rgb_map(here / "whole.tif")
    with rasterio.open(whole) as src:
        r, g, b = src.read([1, 2, 3]).astype(np.float32)
        excess = (2 * g - r - b) / np.maximum(r + g + b, 1)  # 0 outside the photos, and nothing says so
        window = ((100, 900), (60, 1100))  # the orthophoto is a part of the map the index was made from
        part = src.read(window=window)
        write(here / "part.tif", part, FINE, corner=(60 * FINE, -100 * FINE), photometric="RGB")
    write(here / "exg.tif", excess[None], FINE, corner=(0.00005, 0))  # a hair off, as other programs may write it
    with rasterio.open(here / "part.tif") as grid, rasterio.open(here / "exg.tif") as index:
        assert band_tiles.same_pixels(index, grid) and not band_tiles.same_pixels(
            index, band_tiles.Grid(grid.crs, grid.transform * Affine.translation(0.3, 0), 10, 10))
    source = training_service.Source("X", here / "sets", {("added", ""): here / "part.tif", ("added", "EXG"): here / "exg.tif"}, {})
    names = training_service.make(source, Options(kind="added", layer="", also=("EXG",), area="full", tile_px=256, format="tif"))
    assert names == ["X_TIF", "X_EXG_TIF"]
    for row in rows(source.root / "X_EXG_TIF"):
        x, y = int(row[3]) + 60, int(row[4]) + 100
        with rasterio.open(source.root / "X_EXG_TIF" / "images" / f"{row[0]}.tif") as src:
            assert np.array_equal(src.read(1), excess[y:y + 256, x:x + 256])
    about = info(source.root / "X_EXG_TIF")
    assert about["map_gsd_cm"] == about["gsd_cm"] and about["shift_px"] < 0.1


def test_from_disk(db):
    tokens = {}
    for name, role in (("ada", "admin"), ("sam", "operator")):
        user = models.User(email=f"{name}@x.org", password_hash=auth.hash_password("password-1"), role=role)
        db.add(user)
        db.flush()
        tokens[name] = auth.create_session(db, user)
    db.commit()
    client = TestClient(app)  # without "with": the API's startup checks Docker

    def call(method, path, who="ada", **kw):
        return client.request(method, f"/api/training/{path}", headers={"Authorization": f"Bearer {tokens[who]}"}, **kw)

    def add(path: Path, name=None, **what):
        content = path.read_bytes()
        res = call("POST", "uploads", json={"filename": name or path.name, "size_bytes": len(content), **what})
        if res.status_code != 201:
            return res
        up = f"uploads/{res.json()['upload_id']}"
        assert call("POST", f"{up}?offset=0", files={"file": content}).json()["received"] == len(content)
        return call("POST", f"{up}/finish")

    here = _TMP / "disk"
    here.mkdir()
    rgb = rgb_map(here / "RGB_Detailed.tif")
    maps = {layer: other_map(layer, here / f"{layer}_Detailed.tif") for layer in OTHERS}
    made = add(rgb, "North.tif").json()
    assert (made["id"], made["layers"], made["is_rgb"]) == ("North", [], True)
    for layer in ("NDVI", "RED_EDGE", "NIR", "RED"):  # in any order
        assert add(maps[layer], belongs_to="North", layer=layer).status_code == 201
    listed, = call("GET", "orthophotos").json()
    assert listed["layers"] == ["RED", "RED_EDGE", "NIR", "NDVI"]
    folder = training_orthophotos.settings.training_dir / "North"
    assert sorted(p.name for p in folder.iterdir()) == [
        "North.tif", "North_NDVI.tif", "North_NIR.tif", "North_RED.tif", "North_RED_EDGE.tif"]
    assert (folder / "North_NIR.tif").read_bytes() == maps["NIR"].read_bytes()

    # what can't be laid on it is refused, with the reason, and leaves nothing
    far = other_map("GREEN", _TMP / "far.tif", corner=(5000, 0))
    nowhere = other_map("GREEN", _TMP / "nowhere.tif", crs=None)
    for path, layer, reason in ((maps["NIR"], "NIR", "already"), (far, "GREEN", "another place"), (nowhere, "GREEN", "coordinates"),
                                (rgb, "GREEN", "3 bands"), (maps["GREEN"], "../x", "short name"), (maps["GREEN"], "TIF", "short name"),
                                (maps["GREEN"], "NIR_2", "short name"), (maps["GREEN"], "", "short name")):
        res = add(path, belongs_to="North", layer=layer)
        assert res.status_code == 422 and reason in res.json()["detail"], (layer, res.text)
    assert "not there" in add(maps["GREEN"], belongs_to="South", layer="GREEN").json()["detail"]
    assert not list((training_orthophotos.settings.training_dir / ".uploads").iterdir())
    assert len(list(folder.iterdir())) == 5

    # cut together
    about = call("GET", "orthophotos/North").json()
    assert [(m["layer"], m["grid"]) for m in about["maps"]] == [(x, "") for x in ("", "RED", "RED_EDGE", "NIR", "NDVI")]
    options = {"kind": "added", "layer": "", "also": ["RED", "RED_EDGE", "NIR", "NDVI"], "area": "full", "tile_px": 256, "format": "jpg"}

    def cut(options):
        assert call("POST", "orthophotos/North/sets", json=options).status_code == 202
        for _ in range(300):
            job = call("GET", "orthophotos/North/job").json()
            if job["finished_at"] and job["status"] in ("COMPLETED", "FAILED"):
                return job["status"]
            time.sleep(0.1)
        raise AssertionError("not finished")

    assert cut(options) == "COMPLETED"
    sets = call("GET", "orthophotos/North").json()["sets"]
    assert [s["name"] for s in sets] == ["North_RGB", "North_RED", "North_RED_EDGE", "North_NIR", "North_NDVI"]
    assert {s["group"] for s in sets} == {"North"} and len({s["images"] for s in sets}) == 1
    assert {tuple(s["samples"]) for s in sets} == {tuple(sets[0]["samples"])}  # the page shows the same squares of each
    for s in sets:
        small = call("GET", f"orthophotos/North/sets/{s['name']}/images/{s['samples'][0]}?small=true")
        assert Image.open(io.BytesIO(small.content)).format == "WEBP"

    # one ZIP of them all
    archive = call("GET", "orthophotos/North/sets/North_NIR/download?together=true")
    assert archive.headers["content-disposition"].endswith("''North_all.zip")
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert z.testzip() is None and len(z.namelist()) == 5 * (sets[0]["images"] + 2)
        assert {n.split("/")[0] for n in z.namelist()} == {s["name"] for s in sets}

    # a map can be taken away again; its pictures stay
    assert call("DELETE", "orthophotos/North/layers/NIR", "sam").status_code == 403
    assert call("DELETE", "orthophotos/North/layers/NIR").status_code == 204 and not (folder / "North_NIR.tif").exists()
    assert {call("DELETE", f"orthophotos/North/layers/{x}").status_code for x in ("NIR", "GREEN", "..%2FNorth")} == {404}
    assert len(call("GET", "orthophotos/North").json()["sets"]) == 5
    assert call("POST", "orthophotos/North/estimate", json=options).status_code == 422  # no NIR any more

    # a band on its own takes no others, and is cut in its own pixels as before; its grey pictures are not called RGB
    assert add(maps["NIR"]).json()["is_rgb"] is False
    assert call("GET", "orthophotos/NIR_Detailed").json()["maps"][0]["grid"] == ""
    said = call("POST", "orthophotos/NIR_Detailed/estimate", json={**options, "also": [], "format": "both"}).json()
    assert said["folders"] == ["NIR_Detailed_JPG", "NIR_Detailed_TIF"]
    assert "only be added to an RGB" in add(maps["RED"], belongs_to="NIR_Detailed", layer="RED").json()["detail"]
    assert call("DELETE", "orthophotos/NIR_Detailed").json()["files_left"] == 0
    (folder / "North_RED" / "images" / "labels.json").write_text("{}")
    assert call("DELETE", "orthophotos/North").json() == {"deleted": "North", "files_left": 1}
    assert [p.name for p in folder.rglob("*") if p.is_file()] == ["labels.json"]


def main():
    db = SessionLocal()
    try:
        test_kinds_of_files()
        test_same_squares(db)
        test_pictures(db)
        test_one_decision(db)
        test_added_later(db)
        test_off(db)
        test_heights(db)
        test_rgb_index(db)
        test_from_disk(db)
    finally:
        db.close()
    shutil.rmtree(_TMP, ignore_errors=True)  # 200 MB; stays when a check fails, to be looked at
    print("training bands: all checks passed")


if __name__ == "__main__":
    main()
