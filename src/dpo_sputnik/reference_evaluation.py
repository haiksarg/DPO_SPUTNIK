"""Evaluate two frozen vegetation masks on spatially held-out reference cells."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import rasterio
from rasterio.warp import transform
from rasterio.windows import Window

from dpo_sputnik.mask import NO_DATA
from dpo_sputnik.reference_points import grid_key, locate, read_points

LIGHTING = ("sunlit", "shadow", "unknown")
OUTCOME = {(0, 0): "tn", (0, 1): "fp", (1, 0): "fn", (1, 1): "tp"}
MIN_GROUP_SIZE = 10
ERROR_MAP = "evaluation_errors.geojson"


def _metrics(counts):
    tp, tn, fp, fn = (counts[key] for key in ("tp", "tn", "fp", "fn"))
    n = tp + tn + fp + fn
    limitations = []
    if n < MIN_GROUP_SIZE:
        limitations.append("fewer_than_10_scored")
    if tp + fn == 0:
        limitations.append("no_reference_vegetation")
    if tn + fp == 0:
        limitations.append("no_reference_background")
    return {
        "n_reference": n + counts["nodata"],
        "n": n,
        "excluded_nodata": counts["nodata"],
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "iou": tp / (tp + fp + fn) if tp + fp + fn else None,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "limitations": limitations,
    }


def _mask_metadata(dataset):
    if (
        dataset.driver != "GTiff"
        or dataset.dtypes != ("uint8",)
        or dataset.nodata != NO_DATA
    ):
        raise ValueError(
            f"{dataset.name}: expected a single uint8 GeoTIFF with NoData 255"
        )
    tags = dataset.tags()
    day = tags.get("acquisition_date", "")
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
        threshold = float(tags["ndvi_threshold"])
        if not -1 <= threshold <= 1:
            raise ValueError
        scene_id = tags["scene_id"]
        if not scene_id.strip():
            raise ValueError
    except (ValueError, KeyError) as error:
        raise ValueError(
            f"{dataset.name}: invalid acquisition_date, scene_id or ndvi_threshold tag"
        ) from error
    return day, scene_id, threshold


def _score_day(dataset, points, mistakes):
    groups = {name: Counter() for name in LIGHTING}
    cells = locate(points, dataset)
    for point, (row, col) in zip(points, cells, strict=True):
        sample = dataset.read(1, window=Window(col, row, 1, 1), masked=True)
        prediction = int(sample.data[0, 0])
        if sample.count() == 0 or prediction == NO_DATA:
            outcome = "nodata"
        else:
            if prediction not in (0, 1):
                raise ValueError(
                    f"{dataset.name}: invalid mask class {prediction} at ({row}, {col})"
                )
            outcome = OUTCOME[point.label, prediction]
            if outcome in ("fp", "fn"):
                mistakes.append((point, prediction, outcome))
        groups[point.lighting][outcome] += 1

    report = _metrics(sum(groups.values(), Counter()))
    if report["tp"] + report["fn"] == 0 or report["tn"] + report["fp"] == 0:
        raise ValueError(
            f"{dataset.name}: both evaluation classes must remain after NoData exclusion "
            f"(vegetation={report['tp'] + report['fn']}, background={report['tn'] + report['fp']}, "
            f"excluded_nodata={report['excluded_nodata']})"
        )
    report["by_lighting"] = {name: _metrics(counts) for name, counts in groups.items()}
    return report


def _errors_geojson(mistakes):
    features = []
    if mistakes:
        lon, lat = transform(
            f"EPSG:{mistakes[0][0].epsg}",
            "EPSG:4326",
            [point.x for point, _, _ in mistakes],
            [point.y for point, _, _ in mistakes],
        )
        for (point, prediction, outcome), x, y in zip(mistakes, lon, lat, strict=True):
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [x, y]},
                    "properties": {
                        "point_id": point.point_id,
                        "park_id": point.park_id,
                        "date": point.date,
                        "label": point.label,
                        "prediction": prediction,
                        "outcome": outcome,
                        "lighting": point.lighting,
                        "reference_source": point.reference_source,
                        "reference_date": point.reference_date,
                    },
                }
            )
    return {"type": "FeatureCollection", "features": features}


def _sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _evaluate(reference, masks, output, scenes=None, expected_threshold=None):
    if len(masks) != 2 or (scenes is not None and len(scenes) != 2):
        raise ValueError("Evaluation requires exactly two masks, one per date")
    points = read_points(reference)
    dates = {point.date for point in points}
    evaluation = [point for point in points if point.split == "evaluation"]
    by_date = {}
    inputs = {}
    mistakes = []
    grid = None
    threshold = expected_threshold
    scene_ids = set()

    for index, mask in enumerate(masks):
        with rasterio.open(mask) as dataset:
            day, scene_id, mask_threshold = _mask_metadata(dataset)
            if day in by_date or day not in dates or scene_id in scene_ids:
                raise ValueError(
                    f"{mask}: expected unique scene IDs and reference dates"
                )
            mask_grid = grid_key(dataset)
            if grid is not None and grid != mask_grid:
                raise ValueError("Masks must use the same grid")
            grid = mask_grid
            if threshold is not None and threshold != mask_threshold:
                raise ValueError(
                    f"{mask}: ndvi_threshold differs from the frozen threshold"
                )
            threshold = mask_threshold
            if scenes is not None:
                scene = scenes[index]
                if (day, scene_id) != (scene.date.isoformat(), scene.scene_id):
                    raise ValueError(f"{mask}: tags disagree with configured scene")
                with rasterio.open(scene.red) as red:
                    if grid_key(red) != mask_grid:
                        raise ValueError(f"{mask}: grid differs from configured scene")
            scene_ids.add(scene_id)
            selected = [point for point in evaluation if point.date == day]
            by_date[day] = _score_day(dataset, selected, mistakes)
            inputs[day] = {
                "scene_id": scene_id,
                "mask_sha256": _sha256(mask),
                "auxiliary_sha256": {
                    Path(file).name: _sha256(Path(file))
                    for file in dataset.files
                    if Path(file).resolve() != mask.resolve()
                },
            }
    if set(by_date) != dates:
        raise ValueError("Reference dates must match the two mask dates")

    report = {
        "split": "evaluation",
        "positive_class": 1,
        "ndvi_threshold": threshold,
        "reference_sha256": _sha256(reference),
        "inputs_by_date": inputs,
        "by_date": by_date,
        "error_map": ERROR_MAP,
    }
    for name, document in (
        ("evaluation.json", report),
        (ERROR_MAP, _errors_geojson(mistakes)),
    ):
        (output / name).write_text(
            json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )


def run(context):
    """Evaluation stage for the project pipeline, after mask generation."""
    _evaluate(
        context.config.reference,
        context.masks,
        context.output,
        context.scenes,
        context.config.threshold,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument(
        "--mask", type=Path, action="append", required=True, help="pass once per date"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="new result directory"
    )
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise FileExistsError(f"Output directory already exists: {args.output}")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output.parent) as temp:
            result = Path(temp) / "results"
            result.mkdir()
            _evaluate(args.reference, args.mask, result)
            result.rename(args.output)
    except (OSError, rasterio.errors.RasterioError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
