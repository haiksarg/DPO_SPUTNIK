"""Select one NDVI threshold on calibration blocks from both dates."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio

from dpo_sputnik.mask import NO_DATA, classify_vegetation
from dpo_sputnik.reference_points import grid_key, locate, read_points
from dpo_sputnik.scene import Scene


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _samples(scene, points):
    with (
        rasterio.open(scene.red) as red,
        rasterio.open(scene.nir) as nir,
        rasterio.open(scene.valid) as valid,
    ):
        grid = grid_key(red)
        for band in (red, nir, valid):
            if band.count != 1 or grid_key(band) != grid:
                raise ValueError(
                    f"{band.name}: expected a single band on the scene grid"
                )

        locate(points, red)
        centers = [(point.x, point.y) for point in points]
        red_values, nir_values, validity = (
            np.ma.concatenate(list(band.sample(centers, indexes=1, masked=True)))
            for band in (red, nir, valid)
        )
        if not np.isin(validity.compressed(), (0, 1)).all():
            raise ValueError(f"{valid.name}: expected validity values 0 or 1")
        # GDAL can store a validity mask in an external .msk alongside a TIFF.
        inputs = {
            name: {Path(file).name: _sha256(Path(file)) for file in band.files}
            for name, band in (("red", red), ("nir", nir), ("valid", valid))
        }
    return (
        grid,
        red_values.astype("float64").filled(np.nan),
        nir_values.astype("float64").filled(np.nan),
        (validity == 1).filled(False),
        inputs,
    )


def calibrate(reference: Path, manifests: list[Path], thresholds: list[float]) -> dict:
    if len(manifests) != 2:
        raise ValueError("Provide two --scene manifests, one for each date")
    thresholds = sorted(set(thresholds))
    if not thresholds or any(
        not math.isfinite(t) or not -1 <= t <= 1 for t in thresholds
    ):
        raise ValueError("Thresholds must be finite values in [-1, 1]")
    scenes = [Scene.from_manifest(path) for path in manifests]
    dates = {scene.date.isoformat() for scene in scenes}
    if len(dates) != 2 or scenes[0].scene_id == scenes[1].scene_id:
        raise ValueError("Provide two distinct scenes with different dates")
    points = [p for p in read_points(reference) if p.split == "calibration"]
    if {p.date for p in points} != dates:
        raise ValueError("Calibration dates must match the two scenes")

    counts = {
        t: {"threshold": t, "tp": 0, "tn": 0, "fp": 0, "fn": 0} for t in thresholds
    }
    by_date = {}
    scene_inputs = {}
    common_grid = None
    for path, scene in zip(manifests, scenes, strict=True):
        day = scene.date.isoformat()
        selected = [point for point in points if point.date == day]
        labels = np.array([point.label for point in selected])
        grid, red, nir, valid, inputs = _samples(scene, selected)
        if common_grid is not None and grid != common_grid:
            raise ValueError("The two scenes must use the same grid")
        common_grid = grid
        scene_inputs[day] = {
            "scene_id": scene.scene_id,
            "manifest_sha256": _sha256(path),
            "band_sha256": inputs,
        }
        for t in thresholds:
            prediction = classify_vegetation(red, nir, valid, t)
            group = counts[t]
            group["tp"] += int(np.count_nonzero((prediction == 1) & (labels == 1)))
            group["tn"] += int(np.count_nonzero((prediction == 0) & (labels == 0)))
            group["fp"] += int(np.count_nonzero((prediction == 1) & (labels == 0)))
            group["fn"] += int(np.count_nonzero((prediction == 0) & (labels == 1)))
        # The mask's NoData rule is independent of the selected threshold.
        n_usable = int(np.count_nonzero(prediction != NO_DATA))
        if not n_usable:
            raise ValueError(f"{day}: no usable calibration observations")
        by_date[day] = {
            "n_calibration": len(selected),
            "n_usable": n_usable,
            "n_nodata": len(selected) - n_usable,
        }

    for group in counts.values():
        if group["tp"] + group["fn"] == 0 or group["tn"] + group["fp"] == 0:
            raise ValueError(
                "Usable calibration observations must include both classes"
            )
        group["iou"] = group["tp"] / (group["tp"] + group["fp"] + group["fn"])
    best = max(counts.values(), key=lambda row: (row["iou"], -row["threshold"]))
    return {
        "criterion": "maximum pooled vegetation IoU on usable calibration observations",
        "tie_break": "lowest threshold",
        "selected_threshold": best["threshold"],
        "by_date": by_date,
        "candidates": list(counts.values()),
        "inputs": {"reference_sha256": _sha256(reference), "scenes": scene_inputs},
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--scene", type=Path, action="append", required=True)
    parser.add_argument("--thresholds", type=float, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        protected = [args.reference, *args.scene]
        for manifest in args.scene:
            scene = Scene.from_manifest(manifest)
            protected.extend((scene.red, scene.nir, scene.valid))
        if args.output.resolve() in {path.resolve() for path in protected}:
            raise ValueError("Output must be distinct from all inputs")
        report = calibrate(args.reference, args.scene, args.thresholds)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output.parent) as temp:
            target = Path(temp) / "calibration.json"
            target.write_text(
                json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n",
                encoding="utf-8",
            )
            target.replace(args.output)
    except (OSError, rasterio.errors.RasterioError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
