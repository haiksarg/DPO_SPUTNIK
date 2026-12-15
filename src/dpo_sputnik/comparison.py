import csv
import json
from pathlib import Path

import numpy as np
import rasterio

from dpo_sputnik.pipeline import EVALUATION_FILE, STATISTICS_FILES
from dpo_sputnik.project import SEASONS, mask_filenames


def _mask_matches(expected: Path, actual: Path) -> bool:
    with rasterio.open(expected) as left, rasterio.open(actual) as right:
        if (left.shape, left.count, left.crs, left.transform, left.nodata) != (
            right.shape,
            right.count,
            right.crs,
            right.transform,
            right.nodata,
        ):
            return False
        return all(
            np.array_equal(left.read(1, window=window), right.read(1, window=window))
            for _, window in left.block_windows(1)
        )


def _table(path: Path) -> list:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, None)
        return [header, *sorted(reader)]


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def compare_results(expected: Path, actual: Path) -> dict:
    if expected.resolve() == actual.resolve():
        raise ValueError("Provide two separate result directories")
    left = _json(expected / "run.json")
    right = _json(actual / "run.json")
    if left.get("status") != "passed" or right.get("status") != "passed":
        raise ValueError("Comparison requires two successful runs")
    periods = tuple(left["parameters"].get("periods", SEASONS))
    if periods != tuple(right["parameters"].get("periods", SEASONS)):
        return {"passed": False, "checks": {"periods": False}}
    checks = {
        "source_commit": left["environment"].get("git_commit")
        == right["environment"].get("git_commit"),
        "inputs_and_parameters": all(
            left[key] == right[key] for key in ("inputs", "parameters")
        ),
        **{
            name: _mask_matches(expected / name, actual / name)
            for name in mask_filenames(periods)
        },
        **{
            name: _table(expected / name) == _table(actual / name)
            for name in STATISTICS_FILES[:2]
        },
        EVALUATION_FILE: _json(expected / EVALUATION_FILE)["by_date"]
        == _json(actual / EVALUATION_FILE)["by_date"],
    }
    return {"passed": all(checks.values()), "checks": checks}
