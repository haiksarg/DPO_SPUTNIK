import csv
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from dpo_sputnik.cli import main
from dpo_sputnik.pipeline import PARK_COLUMNS, SEASON_COLUMNS
from dpo_sputnik.release import build_manifest, verify_manifest

DAYS = ("2026-08-24", "2026-10-01")
PARKS = tuple(f"park-{n}" for n in range(4))


def _write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def prepared_project(tmp_path, monkeypatch):
    for season, day in zip(("summer", "autumn"), DAYS, strict=True):
        directory = tmp_path / season
        directory.mkdir()
        (directory / "scene.json").write_text(
            json.dumps(
                {
                    "scene_id": f"TEST_{season}",
                    "date": day,
                    "red": "red.tif",
                    "nir": "nir.tif",
                    "valid": "valid.tif",
                }
            ),
            encoding="utf-8",
        )
        for name, grid in (
            ("red", [[1, 1], [1, 1]]),
            ("nir", [[3, 1], [2, 4]]),
            ("valid", [[1, 1], [0, 1]]),
        ):
            with rasterio.open(
                directory / f"{name}.tif",
                "w",
                driver="GTiff",
                width=2,
                height=2,
                count=1,
                dtype="uint8",
                crs="EPSG:32637",
                transform=from_origin(557000, 5234000, 10, 10),
            ) as raster:
                raster.write(np.asarray(grid, dtype="uint8"), 1)
        with rasterio.open(
            directory / "rgb.tif",
            "w",
            driver="GTiff",
            width=2,
            height=2,
            count=3,
            dtype="uint8",
            crs="EPSG:32637",
            transform=from_origin(557000, 5234000, 10, 10),
        ) as raster:
            raster.write(np.ones((3, 2, 2), dtype="uint8"))

    with closing(sqlite3.connect(tmp_path / "parks.gpkg")) as db, db:
        db.execute(
            "CREATE TABLE gpkg_geometry_columns (table_name, geometry_type_name, srs_id)"
        )
        db.execute(
            "INSERT INTO gpkg_geometry_columns VALUES ('parks', 'POLYGON', 32637)"
        )
        db.execute("CREATE TABLE parks (park_id, park_name)")
        db.executemany(
            "INSERT INTO parks VALUES (?, ?)", [(park, park) for park in PARKS]
        )
    with closing(sqlite3.connect(tmp_path / "reference.gpkg")) as db, db:
        db.execute(
            'CREATE TABLE "reference" (point_id, park_id, date, label, split, reference_source, reference_date)'
        )
        db.executemany(
            'INSERT INTO "reference" VALUES (?, ?, ?, ?, ?, ?, ?)',
            [
                (
                    f"{day}-{split}-{label}",
                    PARKS[label],
                    day,
                    label,
                    split,
                    "synthetic",
                    day,
                )
                for day in DAYS
                for split in ("calibration", "evaluation")
                for label in (0, 1)
            ],
        )

    statistics = ModuleType("test_statistics")
    evaluation = ModuleType("test_evaluation")
    calls = []

    def run_statistics(context):
        calls.append("statistics")
        with rasterio.open(context.masks[0]) as mask:
            assert mask.read(1).tolist() == [[1, 0], [255, 1]]
        first = [
            {
                "park_id": park,
                "date": scene.date.isoformat(),
                "scene_id": scene.scene_id,
            }
            for park in PARKS
            for scene in context.scenes
        ]
        second = [
            {"park_id": park, "summer_date": DAYS[0], "autumn_date": DAYS[1]}
            for park in PARKS
        ]
        _write_csv(context.output / "park_vegetation.csv", PARK_COLUMNS, first)
        _write_csv(context.output / "season_comparison.csv", SEASON_COLUMNS, second)
        for name in ("parks.qgz", "map.png"):
            (context.output / name).write_bytes(b"fixture")

    def run_evaluation(context):
        calls.append("evaluation")
        (context.output / "evaluation.json").write_text(
            json.dumps(
                {"by_date": {day: {"tp": 1, "tn": 1, "fp": 0, "fn": 0} for day in DAYS}}
            ),
            encoding="utf-8",
        )

    statistics.run = run_statistics
    evaluation.run = run_evaluation
    monkeypatch.setitem(sys.modules, statistics.__name__, statistics)
    monkeypatch.setitem(sys.modules, evaluation.__name__, evaluation)
    config = tmp_path / "project.json"
    config.write_text(
        json.dumps(
            {
                "summer_scene": "summer/scene.json",
                "autumn_scene": "autumn/scene.json",
                "parks": "parks.gpkg",
                "reference": "reference.gpkg",
                "ndvi_threshold": 0.4,
                "min_coverage_pct": 90,
                "statistics_module": statistics.__name__,
                "evaluation_module": evaluation.__name__,
            }
        ),
        encoding="utf-8",
    )
    return config, calls


def _run(config: Path, destination: Path) -> Path:
    main(["run", "--config", str(config), "--run-dir", str(destination)])
    return destination / "results"


def _report(path: Path) -> dict:
    return json.loads((path / "run.json").read_text(encoding="utf-8"))


def test_full_run_is_repeatable_and_exports_provenance(prepared_project, tmp_path):
    config, calls = prepared_project
    first_path = _run(config, tmp_path / "first")
    second_path = _run(config, tmp_path / "second")
    first, second = _report(first_path), _report(second_path)
    assert first["status"] == second["status"] == "passed"
    assert [stage["name"] for stage in first["stages"]] == [
        "validate",
        "mask",
        "statistics",
        "evaluation",
        "export",
    ]
    assert all(stage["status"] == "passed" for stage in first["stages"])
    assert first["inputs"] == second["inputs"]
    assert first["outputs"] == second["outputs"]
    assert first["peak_rss_bytes"] > 0
    assert first["seconds"] > 0
    assert calls == ["statistics", "evaluation"] * 2
    comparison = tmp_path / "comparison.json"
    args = [
        "compare",
        "--expected",
        str(first_path),
        "--actual",
        str(second_path),
        "--output",
        str(comparison),
    ]
    main(args)
    assert json.loads(comparison.read_text(encoding="utf-8"))["passed"]
    with rasterio.open(second_path / "vegetation_summer.tif", "r+") as dataset:
        dataset.write(np.zeros((2, 2), dtype="uint8"), 1)
    with pytest.raises(SystemExit) as failure:
        main(args)
    assert failure.value.code == 2
    assert not json.loads(comparison.read_text(encoding="utf-8"))["checks"][
        "vegetation_summer.tif"
    ]


def test_invalid_scene_stops_before_statistics(prepared_project, tmp_path, capsys):
    config, calls = prepared_project
    (tmp_path / "summer/nir.tif").unlink()
    destination = tmp_path / "failed"
    with pytest.raises(SystemExit) as failure:
        _run(config, destination)
    assert failure.value.code == 2
    assert "nir.tif" in capsys.readouterr().err
    assert calls == []
    assert not (destination / "results").exists()
    report = _report(destination)
    assert report["status"] == "failed"
    assert [stage["name"] for stage in report["stages"]] == ["validate"]


def test_adapter_failure_leaves_no_public_results(
    prepared_project, tmp_path, monkeypatch
):
    config, calls = prepared_project
    monkeypatch.delattr(sys.modules["test_evaluation"], "run")
    destination = tmp_path / "failed"
    with pytest.raises(SystemExit):
        _run(config, destination)
    assert not (destination / "results").exists()
    assert _report(destination)["stages"][-1]["name"] == "evaluation"
    assert calls == ["statistics"]


def test_release_verifies_independent_review_and_hashes(
    prepared_project, tmp_path, monkeypatch
):
    config, _ = prepared_project
    commit = "a" * 40
    monkeypatch.setattr(
        "dpo_sputnik.pipeline.environment",
        lambda: {"git_commit": commit, "git_dirty": False},
    )
    package = _run(config, tmp_path / "run")
    for name in ("report.pdf", "slides.pdf", "demo.md"):
        (package / name).write_bytes(b"test material")
    options = {
        "tag": "v1.0",
        "prepared_by": "haiksarg",
        "report": "report.pdf",
        "slides": "slides.pdf",
        "demo": "demo.md",
    }
    build_manifest(package, **options)
    assert verify_manifest(package)["status"] == "candidate"
    with pytest.raises(ValueError, match="independent reproduction"):
        verify_manifest(package, require_reviewed=True)
    review = {
        "reviewed_by": "icy07",
        "result": "matched",
        "commit": commit,
        "evidence": "https://example.test/verification",
        "ci_url": "https://example.test/ci",
    }
    (package / "review.json").write_text(
        json.dumps({**review, "reviewed_by": "haiksarg"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="independently"):
        build_manifest(package, **options, review="review.json")
    (package / "review.json").write_text(json.dumps(review), encoding="utf-8")
    build_manifest(package, **options, review="review.json")
    assert (
        verify_manifest(package, require_reviewed=True)["review"]["reviewed_by"]
        == "icy07"
    )
    (package / "park_vegetation.csv").write_bytes(b"changed")
    with pytest.raises(ValueError, match="differ"):
        verify_manifest(package)
