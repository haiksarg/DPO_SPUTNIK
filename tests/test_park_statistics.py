"""Control inputs with hand-computed areas for the statistics stage.

Grid: 5 x 4 cells of 10 m in EPSG:32618 (WGS 84 / UTM 18N), upper-left corner (557000, 5234000).
Cell (row r, col c) spans x 557000 + 10c ... +10, y 5234000 - 10(r + 1) ... +10.

Park "A" is x 557000..557025, y 5233980..5234000: 500 m2 = 0.05 ha. Columns 0 and 1
of rows 0-1 are whole cells (100 m2), column 2 is cut by the boundary (50 m2).

    spring rows 0-1, cols 0-2   summer rows 0-1, cols 0-2
        1    1    0                 0  255    1
        0  255    1                 1    1    1

Spring: valid 100+100+50 + 100+50 = 400 m2, vegetation 100+100 + 50 = 250 m2,
62.50 % of the valid area, coverage 400/500 = 80.00 %.
Summer: valid 100+50 + 100+100+50 = 400 m2, vegetation 50 + 250 = 300 m2, 75.00 %.
Cells valid on both dates: (0,0), (0,2), (1,0), (1,2) = 100+50+100+50 = 300 m2,
coverage 60.00 %. Spring vegetation there 100+50 = 150 m2 -> 50.00 %, summer
50+100+50 = 200 m2 -> 66.67 %, change (summer minus spring) +16.67 percentage points.

Park "B" is x 557030..557050, y 5233970..5233990 (400 m2): all its cells are
NoData on both dates, so its shares stay empty.
"""

import csv
import sqlite3
import struct
from contextlib import closing

import numpy as np
import pytest
import rasterio
import shapely
from rasterio.crs import CRS
from rasterio.transform import from_origin

from dpo_sputnik.park_statistics import (
    PARK_COLUMNS,
    SEASON_COLUMNS,
    ContractError,
    main,
    park_cells,
    read_mask,
)

TRANSFORM = from_origin(557000, 5234000, 10, 10)
PARK_A = shapely.box(557000, 5233980, 557025, 5234000)
PARK_B = shapely.box(557030, 5233970, 557050, 5233990)
SPRING = [
    [1, 1, 0, 0, 0],
    [0, 255, 1, 255, 255],
    [0, 0, 0, 255, 255],
    [0, 0, 0, 0, 0],
]
SUMMER = [
    [0, 255, 1, 0, 0],
    [1, 1, 1, 255, 255],
    [0, 0, 0, 255, 255],
    [0, 0, 0, 0, 0],
]


def write_gpkg(path, parks, srs_id=32618, geometry_type="POLYGON"):
    """Write a minimal GeoPackage layer 'parks' without GDAL."""
    wkt = CRS.from_epsg(srs_id).to_wkt()
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            """
            PRAGMA application_id = 1196444487;
            PRAGMA user_version = 10400;
            CREATE TABLE gpkg_spatial_ref_sys (
                srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY,
                organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL,
                definition TEXT NOT NULL, description TEXT);
            CREATE TABLE gpkg_contents (
                table_name TEXT PRIMARY KEY, data_type TEXT NOT NULL,
                identifier TEXT UNIQUE, description TEXT DEFAULT '',
                last_change DATETIME NOT NULL
                    DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER);
            CREATE TABLE gpkg_geometry_columns (
                table_name TEXT NOT NULL, column_name TEXT NOT NULL,
                geometry_type_name TEXT NOT NULL, srs_id INTEGER NOT NULL,
                z TINYINT NOT NULL, m TINYINT NOT NULL,
                PRIMARY KEY (table_name, column_name));
            CREATE TABLE parks (
                fid INTEGER PRIMARY KEY AUTOINCREMENT, geom BLOB,
                park_id TEXT, park_name TEXT);
            """
        )
        db.executemany(
            "INSERT INTO gpkg_spatial_ref_sys VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("Undefined cartesian SRS", -1, "NONE", -1, "undefined", None),
                ("Undefined geographic SRS", 0, "NONE", 0, "undefined", None),
                (f"EPSG:{srs_id}", srs_id, "EPSG", srs_id, wkt, None),
            ],
        )
        bounds = shapely.total_bounds([geometry for _, _, geometry in parks])
        db.execute(
            "INSERT INTO gpkg_contents VALUES ('parks', 'features', 'parks', '', "
            "strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), ?, ?, ?, ?, ?)",
            (*bounds.tolist(), srs_id),
        )
        db.execute(
            "INSERT INTO gpkg_geometry_columns VALUES ('parks', 'geom', ?, ?, 0, 0)",
            (geometry_type, srs_id),
        )
        for park_id, park_name, geometry in parks:
            min_x, min_y, max_x, max_y = geometry.bounds
            header = b"GP" + bytes([0, 0b11]) + struct.pack("<i", srs_id)
            envelope = struct.pack("<4d", min_x, max_x, min_y, max_y)
            blob = header + envelope + shapely.to_wkb(geometry, byte_order=1)
            db.execute(
                "INSERT INTO parks (geom, park_id, park_name) VALUES (?, ?, ?)",
                (blob, park_id, park_name),
            )
        db.commit()


def write_mask(path, values, scene_id, acquisition_date, **changes):
    profile = {
        "driver": "GTiff",
        "width": 5,
        "height": 4,
        "count": 1,
        "dtype": "uint8",
        "crs": "EPSG:32618",
        "transform": TRANSFORM,
        "nodata": 255,
    }
    profile.update(changes)
    with rasterio.open(path, "w", **profile) as dataset:
        dataset.write(np.array(values, dtype="uint8"), 1)
        dataset.update_tags(scene_id=scene_id, acquisition_date=acquisition_date)


@pytest.fixture
def inputs(tmp_path):
    parks = tmp_path / "parks.gpkg"
    write_gpkg(parks, [("A", "Park A", PARK_A), ("B", "Park B", PARK_B)])
    spring = tmp_path / "spring.tif"
    summer = tmp_path / "summer.tif"
    write_mask(spring, SPRING, "SPRING_SCENE", "2022-03-18")
    write_mask(summer, SUMMER, "SUMMER_SCENE", "2022-07-19")
    return {"parks": parks, "spring": spring, "summer": summer}


def run_cli(inputs, output, min_coverage="90"):
    main(
        [
            "--parks",
            str(inputs["parks"]),
            "--spring-mask",
            str(inputs["spring"]),
            "--summer-mask",
            str(inputs["summer"]),
            "--min-coverage-pct",
            min_coverage,
            "--output-dir",
            str(output),
        ]
    )


def read_table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames), list(reader)


def test_boundary_cell_counts_only_its_part_inside_the_park(inputs):
    cells = park_cells(PARK_A, read_mask(inputs["spring"]))

    areas = {
        (int(r), int(c)): float(a)
        for r, c, a in zip(cells.rows, cells.cols, cells.area_m2, strict=True)
    }
    assert areas == {
        (0, 0): 100.0,
        (0, 1): 100.0,
        (0, 2): 50.0,
        (1, 0): 100.0,
        (1, 1): 100.0,
        (1, 2): 50.0,
    }


def test_polygon_with_hole_keeps_exact_area(inputs):
    ring = shapely.box(557000, 5233960, 557030, 5233980)
    hole = shapely.box(557012, 5233965, 557018, 5233975)
    park = shapely.Polygon(ring.exterior, [hole.exterior])

    cells = park_cells(park, read_mask(inputs["spring"]))

    assert cells.area_m2.sum() == pytest.approx(600 - 60)
    assert cells.area_m2.min() == pytest.approx(70)


def test_tables_match_the_hand_computed_areas(inputs, tmp_path):
    output = tmp_path / "statistics"
    run_cli(inputs, output)

    columns, rows = read_table(output / "park_vegetation.csv")
    assert tuple(columns) == PARK_COLUMNS
    assert rows == [
        {
            "park_id": "A",
            "park_name": "Park A",
            "date": "2022-03-18",
            "scene_id": "SPRING_SCENE",
            "park_area_ha": "0.0500",
            "valid_area_ha": "0.0400",
            "vegetation_area_ha": "0.0250",
            "vegetation_pct": "62.50",
            "coverage_pct": "80.00",
            "quality_flag": "low_coverage",
        },
        {
            "park_id": "A",
            "park_name": "Park A",
            "date": "2022-07-19",
            "scene_id": "SUMMER_SCENE",
            "park_area_ha": "0.0500",
            "valid_area_ha": "0.0400",
            "vegetation_area_ha": "0.0300",
            "vegetation_pct": "75.00",
            "coverage_pct": "80.00",
            "quality_flag": "low_coverage",
        },
        {
            "park_id": "B",
            "park_name": "Park B",
            "date": "2022-03-18",
            "scene_id": "SPRING_SCENE",
            "park_area_ha": "0.0400",
            "valid_area_ha": "0.0000",
            "vegetation_area_ha": "0.0000",
            "vegetation_pct": "",
            "coverage_pct": "0.00",
            "quality_flag": "no_coverage",
        },
        {
            "park_id": "B",
            "park_name": "Park B",
            "date": "2022-07-19",
            "scene_id": "SUMMER_SCENE",
            "park_area_ha": "0.0400",
            "valid_area_ha": "0.0000",
            "vegetation_area_ha": "0.0000",
            "vegetation_pct": "",
            "coverage_pct": "0.00",
            "quality_flag": "no_coverage",
        },
    ]

    columns, rows = read_table(output / "season_comparison.csv")
    assert tuple(columns) == SEASON_COLUMNS
    assert rows == [
        {
            "park_id": "A",
            "spring_date": "2022-03-18",
            "summer_date": "2022-07-19",
            "common_valid_area_ha": "0.0300",
            "common_coverage_pct": "60.00",
            "spring_vegetation_pct": "50.00",
            "summer_vegetation_pct": "66.67",
            "change_pp": "16.67",
            "quality_flag": "low_coverage",
        },
        {
            "park_id": "B",
            "spring_date": "2022-03-18",
            "summer_date": "2022-07-19",
            "common_valid_area_ha": "0.0000",
            "common_coverage_pct": "0.00",
            "spring_vegetation_pct": "",
            "summer_vegetation_pct": "",
            "change_pp": "",
            "quality_flag": "no_coverage",
        },
    ]


def test_full_coverage_is_flagged_ok(inputs, tmp_path):
    write_mask(inputs["spring"], np.zeros((4, 5)), "SPRING_SCENE", "2022-03-18")
    write_mask(inputs["summer"], np.ones((4, 5)), "SUMMER_SCENE", "2022-07-19")
    output = tmp_path / "statistics"
    run_cli(inputs, output)

    _, rows = read_table(output / "season_comparison.csv")
    assert [row["quality_flag"] for row in rows] == ["ok", "ok"]
    assert [row["change_pp"] for row in rows] == ["100.00", "100.00"]


def test_tables_are_reproducible(inputs, tmp_path):
    run_cli(inputs, tmp_path / "first")
    run_cli(inputs, tmp_path / "second")

    for name in ("park_vegetation.csv", "season_comparison.csv"):
        first = (tmp_path / "first" / name).read_bytes()
        assert first == (tmp_path / "second" / name).read_bytes()


def break_input(inputs, tmp_path, failure):
    if failure == "grid":
        with rasterio.open(inputs["summer"], "r+") as dataset:
            dataset.transform = from_origin(557010, 5234000, 10, 10)
        return "grid does not match"
    if failure == "mask-code":
        values = np.array(SPRING)
        values[3, 4] = 7
        write_mask(inputs["spring"], values, "SPRING_SCENE", "2022-03-18")
        return "found 7"
    if failure == "mask-crs":
        write_mask(
            inputs["spring"], SPRING, "SPRING_SCENE", "2022-03-18", crs="EPSG:3857"
        )
        return "expected a WGS 84 / UTM CRS"
    if failure == "zone-mismatch":
        write_mask(
            inputs["spring"], SPRING, "SPRING_SCENE", "2022-03-18", crs="EPSG:32617"
        )
        write_mask(
            inputs["summer"], SUMMER, "SUMMER_SCENE", "2022-07-19", crs="EPSG:32617"
        )
        return "park A is in EPSG:32618, the masks in EPSG:32617"
    if failure == "mask-tags":
        write_mask(inputs["spring"], SPRING, "SPRING_SCENE", "18.03.2022")
        return "acquisition_date"
    if failure == "date-order":
        write_mask(inputs["summer"], SUMMER, "SUMMER_SCENE", "2022-03-01")
        return "spring date before the summer date"
    parks = []
    srs_id = 32618
    if failure == "parks-crs":
        parks, srs_id = [("A", "Park A", PARK_A)], 4326
        expected = "WGS 84 / UTM CRS"
    elif failure == "park-outside-grid":
        parks = [("A", "Park A", shapely.box(557040, 5233990, 557060, 5234000))]
        expected = "beyond the mask grid"
    elif failure == "duplicate-id":
        parks = [("A", "Park A", PARK_A), ("A", "Park B", PARK_B)]
        expected = "unique park_id"
    elif failure == "invalid-geometry":
        bowtie = shapely.Polygon(
            [(557000, 5234000), (557020, 5233980), (557020, 5234000), (557000, 5233980)]
        )
        parks, expected = [("A", "Park A", bowtie)], "invalid geometry"
    inputs["parks"].unlink()
    write_gpkg(inputs["parks"], parks, srs_id=srs_id)
    return expected


@pytest.mark.parametrize(
    "failure",
    [
        "grid",
        "mask-code",
        "mask-crs",
        "zone-mismatch",
        "mask-tags",
        "date-order",
        "parks-crs",
        "park-outside-grid",
        "duplicate-id",
        "invalid-geometry",
    ],
)
def test_contract_error_stops_stage_without_tables(inputs, tmp_path, capsys, failure):
    expected = break_input(inputs, tmp_path, failure)
    output = tmp_path / "statistics"

    with pytest.raises(SystemExit) as exit_error:
        run_cli(inputs, output)

    assert exit_error.value.code == 2
    error = capsys.readouterr().err
    assert "statistics stage stopped" in error
    assert expected in error
    assert not (output / "park_vegetation.csv").exists()
    assert not (output / "season_comparison.csv").exists()


def test_failed_run_keeps_previous_tables(inputs, tmp_path, capsys):
    output = tmp_path / "statistics"
    run_cli(inputs, output)
    before = (output / "park_vegetation.csv").read_bytes()
    break_input(inputs, tmp_path, "grid")

    with pytest.raises(SystemExit):
        run_cli(inputs, output)

    assert (output / "park_vegetation.csv").read_bytes() == before
    assert "grid does not match" in capsys.readouterr().err


def test_contract_error_is_a_value_error():
    assert issubclass(ContractError, ValueError)
