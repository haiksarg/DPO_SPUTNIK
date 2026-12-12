import json
import math
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import rasterio

from dpo_sputnik.mask import open_scene_rasters
from dpo_sputnik.scene import Scene

SEASONS = ("summer", "autumn")


@dataclass(frozen=True)
class Project:
    manifests: tuple[Path, Path]
    parks: Path
    reference: Path
    threshold: float
    min_coverage_pct: float
    statistics_module: str
    evaluation_module: str

    @classmethod
    def read(cls, path: Path) -> "Project":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise TypeError("Project configuration must be a JSON object")
        for key in ("summer_scene", "autumn_scene", "parks", "reference"):
            if not isinstance(data.get(key), str) or not data[key].strip():
                raise ValueError(f"{key}: expected a file path")
        for key in ("statistics_module", "evaluation_module"):
            if not isinstance(data.get(key), str) or not re.fullmatch(
                r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", data[key]
            ):
                raise ValueError(f"{key}: expected an importable Python module name")
        for key, lower, upper in (
            ("ndvi_threshold", -1, 1),
            ("min_coverage_pct", 0, 100),
        ):
            value = data.get(key)
            if type(value) not in (int, float) or not lower <= value <= upper:
                raise ValueError(f"{key}: expected a number in [{lower}, {upper}]")
        return cls(
            manifests=(
                path.parent / data["summer_scene"],
                path.parent / data["autumn_scene"],
            ),
            parks=path.parent / data["parks"],
            reference=path.parent / data["reference"],
            threshold=float(data["ndvi_threshold"]),
            min_coverage_pct=float(data["min_coverage_pct"]),
            statistics_module=data["statistics_module"],
            evaluation_module=data["evaluation_module"],
        )


def validate_inputs(project: Project) -> tuple[tuple[Scene, Scene], set[str]]:
    summer, autumn = (Scene.from_manifest(path) for path in project.manifests)
    if summer.date >= autumn.date or summer.scene_id == autumn.scene_id:
        raise ValueError("Summer and autumn must be distinct scenes in date order")
    grids = []
    for scene in (summer, autumn):
        with open_scene_rasters(scene) as (red, _, _):
            transform = red.transform
            if red.crs.to_epsg() != 32637 or any(
                not math.isclose(value, expected, abs_tol=1e-8)
                for value, expected in zip(
                    (transform.a, transform.b, transform.d, transform.e),
                    (10, 0, 0, -10),
                    strict=True,
                )
            ):
                raise ValueError(f"{scene.scene_id}: expected a 10 m EPSG:32637 grid")
            grids.append((red.shape, transform))
            with rasterio.open(scene.rgb) as rgb:
                if rgb.count != 3 or (rgb.crs, rgb.shape, rgb.transform) != (
                    red.crs,
                    red.shape,
                    transform,
                ):
                    raise ValueError(
                        f"{scene.scene_id}: expected RGB on the shared grid"
                    )
    if grids[0] != grids[1]:
        raise ValueError("Summer and autumn scenes must use the same grid")
    park_ids = read_park_ids(project.parks)
    validate_reference(
        project.reference, park_ids, {summer.date.isoformat(), autumn.date.isoformat()}
    )
    return (summer, autumn), park_ids


def read_park_ids(path: Path) -> set[str]:
    try:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            layer = db.execute(
                "SELECT geometry_type_name, srs_id FROM gpkg_geometry_columns WHERE table_name = 'parks'"
            ).fetchone()
            rows = db.execute("SELECT park_id, park_name FROM parks").fetchall()
    except sqlite3.Error as error:
        raise ValueError(f"{path}: invalid parks GeoPackage: {error}") from error
    if layer not in {("POLYGON", 32637), ("MULTIPOLYGON", 32637)}:
        raise ValueError(f"{path}: expected parks polygon layer in EPSG:32637")
    if len(rows) != 4 or any(
        not isinstance(value, str) or not value.strip() for row in rows for value in row
    ):
        raise ValueError(f"{path}: expected four parks with unique IDs and names")
    ids = {park_id for park_id, _ in rows}
    if len(ids) != 4:
        raise ValueError(f"{path}: park IDs must be unique")
    return ids


def validate_reference(path: Path, park_ids: set[str], dates: set[str]) -> None:
    try:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            rows = db.execute(
                'SELECT point_id, park_id, date, label, split, reference_source, reference_date FROM "reference"'
            ).fetchall()
    except sqlite3.Error as error:
        raise ValueError(f"{path}: invalid reference GeoPackage: {error}") from error
    seen = set()
    calibration = set()
    evaluation = {date: set() for date in dates}
    for point, park, date, label, split, source, reference_date in rows:
        if (
            point is None
            or point == ""
            or (point, date) in seen
            or park not in park_ids
            or date not in dates
            or label not in (0, 1)
            or split not in ("calibration", "evaluation")
            or not source
            or not reference_date
        ):
            raise ValueError(f"{path}: invalid or duplicate reference record {point!r}")
        seen.add((point, date))
        if split == "calibration":
            calibration.add(label)
        else:
            evaluation[date].add(label)
    if calibration != {0, 1} or any(labels != {0, 1} for labels in evaluation.values()):
        raise ValueError(
            f"{path}: expected both classes for calibration and for evaluation on each date"
        )
