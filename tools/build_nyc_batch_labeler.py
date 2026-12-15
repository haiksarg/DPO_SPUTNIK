"""Build the offline NYC reviewer from natural-color control chips and the frozen sample."""

import argparse
import base64
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import fiona
import numpy as np
from PIL import Image

METHOD = {
    "id": "ortho-exg-v1",
    "green_floor": 0.065,
    "possible_floor": 0.020,
    "green_margin": 3,
    "dark_value": 38,
    "max_dark_fraction": 0.15,
    "min_positive_fraction": 0.65,
    "max_possible_negative_fraction": 0.35,
}
SEED = "nyc-compact-v1"
START_COUNTS = {"calibration": 1, "evaluation": 3}


def key(row):
    return row["point_id"], row["date"]


def rank(group_id, point_id):
    return hashlib.sha256(f"{SEED}|{group_id}|{point_id}".encode()).digest()


def compact_sample(samples):
    """Use the same spatial centers across dates and spread them across blocks."""
    dates = {row["date"] for row in samples}
    groups = defaultdict(lambda: defaultdict(list))
    for row in samples:
        groups[row["park_id"], row["split"]][row["point_id"]].append(row)
    if len(dates) != 2 or len(groups) != 8:
        raise ValueError("Expected two dates and both splits in each of four parks")
    first = set()
    priority = {}
    for (park, split), centres in groups.items():
        by_block = defaultdict(list)
        for point_id, rows in centres.items():
            blocks = {tuple(row["block"]) for row in rows}
            if len(blocks) != 1:
                raise ValueError(f"{point_id}: spatial block changes between dates")
            by_block[blocks.pop()].append(point_id)
        ordering = []
        for members in by_block.values():
            members.sort(
                key=lambda point: (len(centres[point]) != len(dates), rank(park, point))
            )
            for position, point_id in enumerate(members):
                ordering.append(
                    (
                        len(centres[point_id]) != len(dates),
                        position,
                        rank(park, point_id),
                        point_id,
                    )
                )
        for order, entry in enumerate(sorted(ordering)):
            unpaired, _, _, point_id = entry
            rows = centres[point_id]
            for row in rows:
                priority[key(row)] = order
            if order < START_COUNTS[split]:
                if unpaired:
                    raise ValueError(f"{park}: too few paired {split} centers")
                first.update(key(row) for row in rows)
    return first, priority


def rgb_suggestion(chip, target):
    """Conservative visible-green screen. Fractions are scores, not probabilities."""
    x, y, width, height = target
    with Image.open(chip) as image:
        if (
            x < 0
            or y < 0
            or width <= 0
            or height <= 0
            or x + width > image.width
            or y + height > image.height
        ):
            raise ValueError(f"{chip}: invalid target bounds")
        pixels = np.asarray(
            image.convert("RGB").crop((x, y, x + width, y + height)), dtype=np.float32
        )
    red, green, blue = pixels.transpose(2, 0, 1)
    maximum = pixels.max(axis=2)
    dark = maximum < METHOD["dark_value"]
    exg = (2 * green - red - blue) / np.maximum(red + green + blue, 1)
    strong_green = (
        (exg >= METHOD["green_floor"])
        & (green >= red + METHOD["green_margin"])
        & (green >= blue + METHOD["green_margin"])
        & ~dark
    )
    possible_green = dark | strong_green | (exg >= METHOD["possible_floor"])
    lower, upper, darkness = (
        float(np.mean(mask)) for mask in (strong_green, possible_green, dark)
    )
    suggestion = None
    if darkness <= METHOD["max_dark_fraction"]:
        if lower >= METHOD["min_positive_fraction"]:
            suggestion = 1
        elif upper <= METHOD["max_possible_negative_fraction"]:
            suggestion = 0
    return {
        "suggestion": suggestion,
        "green_signal_pct": round(100 * lower, 1),
        "possible_green_pct": round(100 * upper, 1),
        "dark_pct": round(100 * darkness, 1),
    }


def build(manifest_path, candidates_path, output, plan):
    raw = manifest_path.read_bytes()
    manifest = json.loads(raw)
    if manifest.get("schema_version") != 1:
        raise ValueError("Unknown sampling manifest version")
    frame = {}
    with fiona.open(candidates_path, layer="candidates") as source:
        for record in source:
            row = dict(record.properties)
            if row["status"] == "pending":
                if key(row) in frame:
                    raise ValueError(f"Duplicated candidate {key(row)}")
                x, y = record.geometry.coordinates
                frame[key(row)] = {
                    "park_id": row["park_id"],
                    "split": row["split"],
                    "block": [int(x // 100), int(y // 100)],
                    "reference_date": row["reference_date"],
                }
    samples = manifest["samples"]
    if len(samples) != len(frame) or {key(row) for row in samples} != frame.keys():
        raise ValueError(
            "Manifest and candidates GeoPackage do not describe the same frame"
        )

    # The core selection is finalized before any RGB score is computed.
    enriched = []
    for row in samples:
        candidate = frame[key(row)]
        if any(
            row[field] != candidate[field] for field in ("park_id", "reference_date")
        ):
            raise ValueError(f"Inconsistent source metadata for {key(row)}")
        enriched.append({**row, **candidate})
    first, priority = compact_sample(enriched)
    images = {}
    inventory = []
    root = manifest_path.parent.resolve()
    for row in enriched:
        chip = (root / row["image"]).resolve()
        target = row["target"]
        if not chip.is_relative_to(root) or any(
            type(value) is not int for value in target
        ):
            raise ValueError(f"Invalid control chip for {key(row)}")
        blob = chip.read_bytes()
        images[row["image"]] = (
            "data:image/png;base64," + base64.b64encode(blob).decode()
        )
        inventory.append(
            {
                **row,
                **rgb_suggestion(chip, target),
                "core": key(row) in first,
                "reserve_order": priority[key(row)],
                "chip_sha256": hashlib.sha256(blob).hexdigest(),
            }
        )
    data = {
        "schema_version": 1,
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "previous_manifest_sha256": manifest.get("previous_manifest_sha256", []),
        "method": METHOD,
        "sampling_seed": SEED,
        "samples": inventory,
    }
    template = (
        Path(__file__).with_name("nyc_batch_labeler.html").read_text(encoding="utf-8")
    )
    payload = json.dumps(
        {**data, "images": images}, ensure_ascii=False, separators=(",", ":")
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        template.replace("<!-- NYC_DATA -->", payload.replace("<", r"\u003c")),
        encoding="utf-8",
    )
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"{len(first)} starting observations, {len(samples) - len(first)} in reserve")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    args = parser.parse_args()
    build(args.manifest, args.candidates, args.output, args.plan)


if __name__ == "__main__":
    main()
