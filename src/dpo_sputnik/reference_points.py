"""Read the independent labels and pair their pixel centres with the shared grid."""

import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import fiona

BLOCK_METRES = 100
REQUIRED_FIELDS = {
    "point_id",
    "park_id",
    "date",
    "label",
    "split",
    "reference_source",
    "reference_date",
}


@dataclass(frozen=True)
class ReferencePoint:
    point_id: str
    park_id: str
    date: str
    label: int
    split: str
    reference_source: str
    reference_date: str
    lighting: str
    x: float
    y: float
    epsg: int


def utm_epsg(crs) -> int | None:
    code = crs.to_epsg() if crs else None
    if code is not None and (32601 <= code <= 32660 or 32701 <= code <= 32760):
        return code
    return None


def block_key(x: float, y: float) -> tuple[int, int]:
    return math.floor(x / BLOCK_METRES), math.floor(y / BLOCK_METRES)


def _text(props, field: str) -> str:
    value = props[field]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: expected a non-empty string")
    return value


def _iso_day(value: str, field: str) -> str:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError(f"{field}: expected YYYY-MM-DD")


def _reference_date(props) -> str:
    field = "reference_date"
    value = _text(props, field)
    if "/" not in value:
        return _iso_day(value, field)
    start, _, end = value.partition("/")
    if _iso_day(start, field) > _iso_day(end, field):
        raise ValueError("reference_date: acquisition range is reversed")
    return value


def read_points(path: Path) -> list[ReferencePoint]:
    """Only accepted human labels belong in this layer. One split per spatial block."""
    points = []
    observed_ids = set()
    observed_centres = set()
    splits = {}
    locations = {}
    with fiona.open(path, layer="reference") as layer:
        epsg = utm_epsg(layer.crs)
        if layer.driver != "GPKG" or epsg is None:
            raise ValueError(f"{path}: expected GeoPackage in WGS 84 / UTM")
        if layer.schema["geometry"] != "Point":
            raise ValueError(f"{path}: expected a Point layer")
        missing = REQUIRED_FIELDS.difference(layer.schema["properties"])
        if missing:
            raise ValueError(f"{path}: missing fields {sorted(missing)}")
        for feature in layer:
            props = feature.properties
            geometry = feature.geometry
            if geometry is None or geometry.type != "Point":
                raise ValueError(
                    f"{path}: missing point geometry on feature {feature.id}"
                )
            x, y = geometry.coordinates
            if not all(map(math.isfinite, (x, y))):
                raise ValueError(f"{path}: non-finite point coordinates")
            key = props["point_id"]
            if type(key) not in (str, int) or not str(key).strip():
                raise ValueError("point_id: expected a non-empty identifier")
            point_id = str(key)
            park_id = _text(props, "park_id")
            day = _iso_day(_text(props, "date"), "date")
            source_date = _reference_date(props)
            label = props["label"]
            if type(label) is not int or label not in (0, 1):
                raise ValueError(
                    f"{point_id}: expected an integer reference label 0 or 1"
                )
            split = props["split"]
            if split not in ("calibration", "evaluation"):
                raise ValueError(f"{point_id}: invalid split")
            lighting = props.get("lighting")
            if lighting is None:
                lighting = "unknown"
            if lighting not in ("sunlit", "shadow", "unknown"):
                raise ValueError(f"{point_id}: invalid lighting")
            if (point_id, day) in observed_ids or (x, y, day) in observed_centres:
                raise ValueError(f"{point_id}: duplicate point on {day}")
            if locations.setdefault(point_id, (park_id, x, y)) != (park_id, x, y):
                raise ValueError(f"{point_id}: centre or park changes between dates")
            if splits.setdefault(block_key(x, y), split) != split:
                raise ValueError(f"{point_id}: spatial block used in both splits")
            observed_ids.add((point_id, day))
            observed_centres.add((x, y, day))
            points.append(
                ReferencePoint(
                    point_id,
                    park_id,
                    day,
                    label,
                    split,
                    _text(props, "reference_source"),
                    source_date,
                    lighting,
                    x,
                    y,
                    epsg,
                )
            )
    if not points:
        raise ValueError(f"{path}: empty reference layer")
    return sorted(points, key=lambda point: (point.date, point.point_id))


def grid_key(dataset):
    transform = dataset.transform
    epsg = utm_epsg(dataset.crs)
    if epsg is None or (transform.a, transform.b, transform.d, transform.e) != (
        10,
        0,
        0,
        -10,
    ):
        raise ValueError(
            f"{dataset.name}: expected a north-up 10 m grid in WGS 84 / UTM"
        )
    return dataset.shape, transform, epsg


def locate(points, dataset) -> list[tuple[int, int]]:
    """Reject off-grid geometries instead of silently snapping to another cell."""
    _, _, epsg = grid_key(dataset)
    cells = []
    seen = set()
    for point in points:
        if point.epsg != epsg:
            raise ValueError(
                f"{point.point_id}: reference CRS differs from {dataset.name}"
            )
        row, col = dataset.index(point.x, point.y)
        if not (0 <= row < dataset.height and 0 <= col < dataset.width):
            raise ValueError(f"{point.point_id}: outside {dataset.name}")
        x, y = dataset.xy(row, col)
        if abs(x - point.x) > 1e-6 or abs(y - point.y) > 1e-6:
            raise ValueError(f"{point.point_id}: expected exact pixel centre")
        observation = (point.date, row, col)
        if observation in seen:
            raise ValueError(f"{point.point_id}: repeated pixel on {point.date}")
        seen.add(observation)
        cells.append((row, col))
    return cells
