"""Park areas, vegetation shares and the seasonal comparison from two masks.

Boundary cells contribute the area of their intersection with the park polygon.
Mask codes follow the data contract: 1 vegetation, 0 observed background,
255 NoData. Percentages with a zero denominator are written as empty fields.
"""

import argparse
import csv
import math
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
import shapely
from rasterio.crs import CRS
from rasterio.errors import RasterioError
from shapely.errors import GEOSException

from dpo_sputnik.cartography import render_maps
from dpo_sputnik.project import SEASONS, season_columns

PARK_COLUMNS = (
    "park_id",
    "park_name",
    "date",
    "scene_id",
    "park_area_ha",
    "valid_area_ha",
    "vegetation_area_ha",
    "vegetation_pct",
    "coverage_pct",
    "quality_flag",
)
SEASON_COLUMNS = season_columns(SEASONS)
PARK_TABLE = "park_vegetation.csv"
SEASON_TABLE = "season_comparison.csv"
PARKS_LAYER = "parks"
CRS_EPSG = 32637
NO_DATA = 255
MASK_CODES = (0, 1, NO_DATA)
SQUARE_METRES_PER_HA = 10_000
# Envelope sizes in the GeoPackage geometry header, by envelope indicator.
ENVELOPE_BYTES = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
# Tolerance for the cell areas of a park adding up to its polygon area.
AREA_TOLERANCE_M2 = 1e-6


class ContractError(ValueError):
    """An input breaks the data contract; the statistics stage stops."""


@dataclass(frozen=True)
class Park:
    park_id: str
    park_name: str
    geometry: shapely.Geometry


@dataclass(frozen=True)
class Mask:
    path: Path
    scene_id: str
    date: date
    values: np.ndarray
    transform: rasterio.Affine
    crs: CRS


@dataclass(frozen=True)
class ParkCells:
    """Grid cells touching a park and the area of each cell inside the park."""

    rows: np.ndarray
    cols: np.ndarray
    area_m2: np.ndarray


def _geometry(blob: bytes, where: str) -> shapely.Geometry:
    """Decode a GeoPackage geometry blob: GP header, optional envelope, WKB."""
    if not isinstance(blob, bytes) or len(blob) < 8 or blob[:2] != b"GP":
        raise ContractError(f"{where}: expected a GeoPackage geometry")
    flags = blob[3]
    envelope = (flags >> 1) & 0b111
    if flags & 0b100000 or envelope not in ENVELOPE_BYTES:
        raise ContractError(f"{where}: unsupported GeoPackage geometry header")
    if flags & 0b10000:
        raise ContractError(f"{where}: empty geometry")
    try:
        return shapely.from_wkb(blob[8 + ENVELOPE_BYTES[envelope] :])
    except (GEOSException, TypeError, ValueError) as error:
        raise ContractError(f"{where}: unreadable geometry ({error})") from error


def read_parks(path: Path, epsg: int = CRS_EPSG) -> list[Park]:
    """Read and check the parks layer of a GeoPackage."""
    try:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            layer = db.execute(
                "SELECT column_name, geometry_type_name, srs_id "
                "FROM gpkg_geometry_columns WHERE table_name = ?",
                (PARKS_LAYER,),
            ).fetchone()
            if layer is None:
                raise ContractError(f"{path}: no '{PARKS_LAYER}' geometry layer")
            column, geometry_type, srs_id = layer
            rows = db.execute(
                f'SELECT park_id, park_name, "{column}" FROM {PARKS_LAYER}'
            ).fetchall()
    except sqlite3.Error as error:
        raise ContractError(f"{path}: unreadable GeoPackage ({error})") from error
    if geometry_type.upper() not in {"POLYGON", "MULTIPOLYGON"} or srs_id != epsg:
        raise ContractError(
            f"{path}: expected a Polygon or MultiPolygon layer in EPSG:{epsg}, "
            f"got {geometry_type} in srs_id {srs_id}"
        )
    parks = []
    for park_id, park_name, blob in rows:
        if not isinstance(park_id, str) or not park_id.strip():
            raise ContractError(f"{path}: every park needs a non-empty park_id")
        if not isinstance(park_name, str) or not park_name.strip():
            raise ContractError(f"{path}: park {park_id} needs a park_name")
        geometry = _geometry(blob, f"{path}: park {park_id}")
        if shapely.get_type_id(geometry) not in (3, 6):
            raise ContractError(f"{path}: park {park_id} is not a polygon")
        if not shapely.is_valid(geometry) or geometry.area <= 0:
            reason = shapely.is_valid_reason(geometry)
            raise ContractError(
                f"{path}: park {park_id} has invalid geometry ({reason})"
            )
        parks.append(Park(park_id, park_name, geometry))
    ids = [park.park_id for park in parks]
    if not parks or len(set(ids)) != len(ids):
        raise ContractError(f"{path}: expected parks with unique park_id")
    return parks


def read_mask(path: Path, epsg: int = CRS_EPSG) -> Mask:
    """Read a vegetation mask and check codes, NoData, CRS and source tags."""
    with rasterio.open(path) as dataset:
        if dataset.count != 1 or dataset.dtypes[0] != "uint8":
            raise ContractError(f"{path}: expected one uint8 band")
        if dataset.nodata != NO_DATA:
            raise ContractError(
                f"{path}: expected NoData {NO_DATA}, got {dataset.nodata}"
            )
        if dataset.crs is None or dataset.crs.to_epsg() != epsg:
            raise ContractError(f"{path}: expected EPSG:{epsg}, got {dataset.crs}")
        transform = dataset.transform
        if transform.b != 0 or transform.d != 0 or transform.a <= 0 or transform.e >= 0:
            raise ContractError(f"{path}: expected a north-up grid without rotation")
        tags = dataset.tags()
        crs = dataset.crs
        values = dataset.read(1)
    unexpected = np.setdiff1d(np.unique(values), MASK_CODES)
    if unexpected.size:
        raise ContractError(
            f"{path}: expected mask codes 0, 1 or {NO_DATA}, "
            f"found {', '.join(map(str, unexpected.tolist()))}"
        )
    scene_id = tags.get("scene_id", "").strip()
    try:
        acquisition_date = date.fromisoformat(tags.get("acquisition_date", ""))
    except ValueError:
        acquisition_date = None
    if not scene_id or acquisition_date is None:
        raise ContractError(f"{path}: expected scene_id and acquisition_date tags")
    return Mask(path, scene_id, acquisition_date, values, transform, crs)


def park_cells(geometry: shapely.Geometry, mask: Mask) -> ParkCells:
    """Cells of the mask grid that intersect the park, with intersection areas."""
    height, width = mask.values.shape
    origin_x, origin_y = mask.transform.c, mask.transform.f
    size_x, size_y = mask.transform.a, -mask.transform.e
    min_x, min_y, max_x, max_y = geometry.bounds
    col_start = math.floor((min_x - origin_x) / size_x)
    col_stop = math.ceil((max_x - origin_x) / size_x)
    row_start = math.floor((origin_y - max_y) / size_y)
    row_stop = math.ceil((origin_y - min_y) / size_y)
    if col_start < 0 or row_start < 0 or col_stop > width or row_stop > height:
        raise ContractError(f"{mask.path}: park extends beyond the mask grid")
    rows, cols = np.meshgrid(
        np.arange(row_start, row_stop), np.arange(col_start, col_stop), indexing="ij"
    )
    rows, cols = rows.ravel(), cols.ravel()
    left = origin_x + cols * size_x
    top = origin_y - rows * size_y
    cells = shapely.box(left, top - size_y, left + size_x, top)
    shapely.prepare(geometry)
    area = shapely.area(shapely.intersection(cells, geometry))
    inside = area > 0
    result = ParkCells(rows[inside], cols[inside], area[inside])
    if abs(result.area_m2.sum() - geometry.area) > AREA_TOLERANCE_M2 * max(
        1, geometry.area
    ):
        raise ContractError(f"{mask.path}: cell areas do not add up to the park area")
    return result


def _ha(square_metres: float) -> str:
    return f"{square_metres / SQUARE_METRES_PER_HA:.4f}"


def _pct(part: float, whole: float) -> float | None:
    return part / whole * 100 if whole > 0 else None


def _fmt(value: float | None) -> str:
    return "" if value is None else f"{value:.2f}"


def _flag(coverage: float | None, min_coverage_pct: float) -> str:
    if not coverage:
        return "no_coverage"
    return "ok" if coverage >= min_coverage_pct else "low_coverage"


def _check_pair(summer: Mask, autumn: Mask) -> None:
    if (summer.values.shape, summer.transform, summer.crs) != (
        autumn.values.shape,
        autumn.transform,
        autumn.crs,
    ):
        raise ContractError(
            f"{autumn.path}: grid does not match {summer.path} "
            "(size, transform or CRS differ)"
        )
    if summer.date >= autumn.date:
        raise ContractError(
            f"expected the summer date before the autumn date in the default configuration, "
            f"got {summer.date} and {autumn.date}"
        )


def compute_tables(
    parks: list[Park],
    summer: Mask,
    autumn: Mask,
    min_coverage_pct: float,
    periods: tuple[str, str] = SEASONS,
) -> tuple[list[dict], list[dict]]:
    """Rows of park_vegetation.csv and season_comparison.csv."""
    if not 0 <= min_coverage_pct <= 100:
        raise ContractError("min_coverage_pct must be between 0 and 100")
    _check_pair(summer, autumn)
    park_rows, season_rows = [], []
    for park in sorted(parks, key=lambda item: item.park_id):
        cells = park_cells(park.geometry, summer)
        park_area = park.geometry.area
        masks = (summer, autumn)
        codes = [mask.values[cells.rows, cells.cols] for mask in masks]
        for mask, code in zip(masks, codes, strict=True):
            valid = cells.area_m2[code != NO_DATA].sum()
            vegetation = cells.area_m2[code == 1].sum()
            coverage = _pct(valid, park_area)
            park_rows.append(
                {
                    "park_id": park.park_id,
                    "park_name": park.park_name,
                    "date": mask.date.isoformat(),
                    "scene_id": mask.scene_id,
                    "park_area_ha": _ha(park_area),
                    "valid_area_ha": _ha(valid),
                    "vegetation_area_ha": _ha(vegetation),
                    "vegetation_pct": _fmt(_pct(vegetation, valid)),
                    "coverage_pct": _fmt(coverage),
                    "quality_flag": _flag(coverage, min_coverage_pct),
                }
            )
        # Both seasonal shares use only the cells observed on both dates.
        common = (codes[0] != NO_DATA) & (codes[1] != NO_DATA)
        common_area = cells.area_m2[common].sum()
        summer_pct, autumn_pct = (
            _pct(cells.area_m2[common & (code == 1)].sum(), common_area)
            for code in codes
        )
        change = None if summer_pct is None else autumn_pct - summer_pct
        common_coverage = _pct(common_area, park_area)
        season_rows.append(
            {
                "park_id": park.park_id,
                f"{periods[0]}_date": summer.date.isoformat(),
                f"{periods[1]}_date": autumn.date.isoformat(),
                "common_valid_area_ha": _ha(common_area),
                "common_coverage_pct": _fmt(common_coverage),
                f"{periods[0]}_vegetation_pct": _fmt(summer_pct),
                f"{periods[1]}_vegetation_pct": _fmt(autumn_pct),
                "change_pp": _fmt(change),
                "quality_flag": _flag(common_coverage, min_coverage_pct),
            }
        )
    return park_rows, season_rows


def write_tables(
    park_rows: list[dict],
    season_rows: list[dict],
    output: Path,
    periods: tuple[str, str] = SEASONS,
) -> None:
    """Publish both CSV files together; on failure neither file is replaced."""
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        staged = []
        for name, columns, rows in (
            (PARK_TABLE, PARK_COLUMNS, park_rows),
            (SEASON_TABLE, season_columns(periods), season_rows),
        ):
            target = Path(temp) / name
            with target.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
            staged.append(target)
        for target in staged:
            target.replace(output / target.name)


def build_statistics(
    parks_path: Path,
    summer_mask: Path,
    autumn_mask: Path,
    min_coverage_pct: float,
    output: Path,
    *,
    epsg: int = CRS_EPSG,
    periods: tuple[str, str] = SEASONS,
) -> tuple[list[dict], list[dict]]:
    parks = read_parks(parks_path, epsg)
    summer, autumn = read_mask(summer_mask, epsg), read_mask(autumn_mask, epsg)
    park_rows, season_rows = compute_tables(
        parks, summer, autumn, min_coverage_pct, periods
    )
    write_tables(park_rows, season_rows, output, periods)
    return park_rows, season_rows


def run(context) -> None:
    """Statistics stage of the project run: tables from the two run masks."""
    periods = getattr(context.config, "periods", SEASONS)
    epsg = getattr(context.config, "epsg", CRS_EPSG)
    summer, autumn = (read_mask(path, epsg) for path in context.masks)
    for scene, mask in zip(context.scenes, (summer, autumn), strict=True):
        if (scene.scene_id, scene.date) != (mask.scene_id, mask.date):
            raise ContractError(
                f"{mask.path}: tags {mask.scene_id} {mask.date} do not match "
                f"scene {scene.scene_id} {scene.date}"
            )
    parks = read_parks(context.config.parks, epsg)
    park_rows, season_rows = compute_tables(
        parks, summer, autumn, context.config.min_coverage_pct, periods
    )
    write_tables(park_rows, season_rows, context.output, periods)
    if all(getattr(scene, "rgb", None) is not None for scene in context.scenes):
        render_maps(context, parks, park_rows)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m dpo_sputnik.park_statistics",
        description="Park vegetation tables from two masks and a parks GeoPackage",
    )
    parser.add_argument("--parks", type=Path, required=True)
    parser.add_argument("--first-mask", "--summer-mask", type=Path, required=True)
    parser.add_argument("--last-mask", "--autumn-mask", type=Path, required=True)
    parser.add_argument("--epsg", type=int, default=CRS_EPSG)
    parser.add_argument(
        "--periods",
        nargs=2,
        choices=("spring", "summer", "autumn", "winter"),
        default=SEASONS,
    )
    parser.add_argument("--min-coverage-pct", type=float, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        build_statistics(
            args.parks,
            args.first_mask,
            args.last_mask,
            args.min_coverage_pct,
            args.output_dir,
            epsg=args.epsg,
            periods=tuple(args.periods),
        )
    except (OSError, RasterioError, ValueError) as error:
        parser.error(f"statistics stage stopped: {error}")


if __name__ == "__main__":
    main()
