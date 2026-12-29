"""The field line of an orthophoto in Training OP: pictures are cut inside it.

A flight has one already, around its photos or from its flight plan. An
orthophoto from somebody's disk gets that of the AgroTwin field on the same
ground. For both, another one can be chosen here: drawn on a picture of the
map, read from a file (KML, KMZ, GeoJSON), or taken from one of the fields.

    <the folder of its pictures>/boundary.geojson    the chosen line (training_service.LINE)

It is for the training pictures only. The field's own outline, its acres and
its crop health stay as they are.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path, PureWindowsPath

import numpy as np
from shapely.errors import ShapelyError
from shapely.geometry import Polygon, box, mapping, shape
from sqlalchemy.orm import Session

from app import models
from app.services import boundary_file_service, crop_service, storage_service, training_service
from app.services.training_service import LINE, Line, Source, TrainingProblem

log = logging.getLogger(__name__)

PICTURE_PX = 2400  # the long side of the picture the line is drawn on
AROUND_M = 1.0  # a map that ends less than this outside a line was cut along it, or along one like it
AROUND = 0.95  # the share of the line outside which a map must go on, to be cut there
CHECKED = 400  # points of the line this is looked at
OTHER_PLACE = "This line shows another place than the orthophoto."


# ---------------------------------------------------------------------------
# the map it is laid on
# ---------------------------------------------------------------------------


def base_map(source: Source) -> tuple[str, Path] | None:
    """The first map with coordinates, and its layer; None: no line can be laid on this orthophoto."""
    import rasterio
    from rasterio.errors import RasterioError

    for (_, layer), path in source.maps.items():
        try:
            with rasterio.open(path) as src:
                if src.crs is not None:
                    return layer, path
        except RasterioError:
            continue
    return None


def _needed_map(source: Source) -> tuple[str, Path]:
    found = base_map(source)
    if found is None:
        raise TrainingProblem("This orthophoto has no coordinates, so a field line can't be laid on it.")
    return found


def picture(source: Source) -> bytes:
    """The map as a small picture (WebP), to see and draw the line on."""
    layer, path = _needed_map(source)
    return _picture(str(path), layer, path.stat().st_mtime_ns)


@lru_cache(maxsize=4)
def _picture(path: str, layer: str, _mtime: int) -> bytes:
    return crop_service.small_picture(Path(path), layer, PICTURE_PX)


# ---------------------------------------------------------------------------
# lines there are
# ---------------------------------------------------------------------------


def fields(db: Session, path: Path) -> list[models.Field]:
    """The fields in AgroTwin whose line lies on the map in `path`, the one most like it first."""
    import rasterio
    from rasterio.warp import transform_bounds

    with rasterio.open(path) as src:
        ground = box(*transform_bounds(src.crs, "EPSG:4326", *src.bounds))
    found = []
    for field in db.query(models.Field).filter(models.Field.boundary_geojson.isnot(None)).order_by(
            models.Field.created_at.desc()):
        try:
            line = shape(json.loads(field.boundary_geojson))
            common = line.intersection(ground).area if line.geom_type == "Polygon" else 0
        except (ValueError, LookupError, TypeError, AttributeError, ShapelyError):
            continue
        if common > line.area / 2:
            found.append((common / line.union(ground).area, field))
    return [field for _, field in sorted(found, key=lambda f: f[0], reverse=True)]


def of_field(field: models.Field) -> Line:
    return Line(json.loads(field.boundary_geojson), "field", field.name)


def first_area(source: Source, line: Line | None, sets: list[dict]) -> str:
    """What is cut unless somebody says otherwise (Options.area): inside the
    line, or the whole map when there is none. Where the line of a field was
    found by itself, the `sets` that are there go first: what is cut next then
    fits their labels. And a map that ends there already stays whole: a cropped
    copy must not be cut again along the line of a neighbouring flight."""
    if line is None:
        return "full"
    if line.made_from != "field" or line.chosen:
        return "field"
    return sets[0]["options"]["area"] if sets else "field" if _goes_on(source, line) else "full"


def _goes_on(source: Source, line: Line) -> bool:
    """The map shows something all around outside the line."""
    import rasterio

    _, path = _needed_map(source)
    seen = training_service.overview(path)
    with rasterio.open(path) as src:
        small = training_service.small_grid(src)
    a, b, _, d, e, _ = small.transform[:6]
    per_m = 1 / (abs(a * e - b * d) ** 0.5 * (small.crs.linear_units_factor[1] if small.crs.is_projected else 111_320))
    around = crop_service.pixel_outline(small, line.geometry).buffer(AROUND_M * per_m)
    points = [around.exterior.interpolate(i / CHECKED, normalized=True) for i in range(CHECKED)]
    x, y = np.floor([p.x for p in points]).astype(int), np.floor([p.y for p in points]).astype(int)
    on = (x >= 0) & (y >= 0) & (x < small.width) & (y < small.height)
    return bool(seen[y[on], x[on]].sum() >= AROUND * CHECKED)


def on_picture(source: Source, line: Line | None) -> dict:
    """The line for drawing: each of its rings (the outer one, then holes) as
    corners in shares of the picture's width and height."""
    import rasterio

    _, path = _needed_map(source)
    with rasterio.open(path) as src:
        size, rings = np.array([src.width, src.height]), []
        if line is not None:
            area = crop_service.pixel_outline(src, line.geometry)
            area = max(getattr(area, "geoms", [area]), key=lambda part: part.area)
            rings = [(np.array(ring.coords)[:-1, :2] / size).tolist() for ring in (area.exterior, *area.interiors)]
    return {"width": int(size[0]), "height": int(size[1]), "rings": rings}


def hectares(line: Line) -> float:
    area = shape(line.geometry)
    return round(sum(boundary_file_service.hectares(part) for part in getattr(area, "geoms", [area])), 4)


# ---------------------------------------------------------------------------
# choosing one
# ---------------------------------------------------------------------------


def draw(source: Source, rings: list[list[tuple[float, float]]]) -> None:
    """Chooses the line with these corners (as from on_picture)."""
    import rasterio
    from rasterio.warp import transform

    _, path = _needed_map(source)
    if not rings or any(len(ring) < 3 for ring in rings):
        raise TrainingProblem("A field line needs three corners or more.")
    with rasterio.open(path) as src:
        placed = []
        for ring in rings:
            x, y = zip(*(src.transform * (x * src.width, y * src.height) for x, y in ring))
            placed.append(list(zip(*transform(src.crs, "EPSG:4326", x, y))))
    area = Polygon(placed[0], placed[1:])
    if not area.is_valid or not area.area:
        raise TrainingProblem("The line crosses itself. Move a corner, or draw it again.")
    _keep(source, Line(mapping(area), "drawn"))


def read(source: Source, raw: bytes, filename: str) -> None:
    """Chooses the outline in a KML, KMZ or GeoJSON file."""
    try:
        found = boundary_file_service.parse(raw, smallest_m2=1)  # a trial plot is small, too
    except boundary_file_service.BoundaryFileError as exc:
        raise TrainingProblem(str(exc)) from exc
    _keep(source, Line(found.geometry, "file", PureWindowsPath(filename).name[:120]))


def take(source: Source, field: models.Field) -> None:
    """Chooses the line of a field in AgroTwin, as it is now."""
    if not field.boundary_geojson:
        raise TrainingProblem("This field has no line yet.")
    _keep(source, of_field(field))


def keep(source: Source) -> None:
    """Before pictures are cut: a line that was found by itself stays the same
    from now on, so that maps cut later get the same squares."""
    line = source.line()
    if line is not None and not line.chosen:
        _keep(source, line)


def forget(source: Source) -> None:
    """Back to the automatic line."""
    (source.root / LINE).unlink(missing_ok=True)


def _keep(source: Source, line: Line) -> None:
    import rasterio

    _, path = _needed_map(source)
    with rasterio.open(path) as src:
        if not crop_service.pixel_outline(src, line.geometry).intersects(box(0, 0, src.width, src.height)):
            raise TrainingProblem(OTHER_PLACE)
    source.root.mkdir(parents=True, exist_ok=True)
    storage_service.write_atomic(source.root / LINE, json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {"made_from": line.made_from, "name": line.name}, "geometry": line.geometry,
    }]}, indent=2, ensure_ascii=False).encode("utf-8"))
    log.info("training: %s: field line from %s %s", source.label, line.made_from, line.name or "")
