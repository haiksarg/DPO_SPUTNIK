"""Join verified manual answers to the frozen candidate geometry and provenance."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import fiona

from dpo_sputnik.reference_points import read_points, utm_epsg

LIGHTING = {"sunlit", "shadow", "unknown"}
IDENTITY = ("point_id", "date")
SOURCE_FIELDS = ("park_id", "reference_date", "reference_source")


def _key(row):
    return tuple(row.get(field) for field in IDENTITY)


def _records(rows, source):
    items = {}
    if not isinstance(rows, list):
        raise TypeError(f"{source}: expected an array of records")
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError(f"{source}: expected a record")
        key = _key(row)
        if any(not isinstance(value, str) or not value.strip() for value in key):
            raise ValueError(f"{source}: invalid point ID or date")
        if key in items:
            raise ValueError(f"{source}: duplicate observation {key}")
        items[key] = row
    return items


def import_reference(candidates_path, manifest_path, answers_path, output):
    if output.exists():
        raise FileExistsError(output)
    payload = manifest_path.read_bytes()
    manifest = json.loads(payload)
    answers = json.loads(answers_path.read_bytes())
    if any(
        not isinstance(doc, dict) or doc.get("schema_version") != 1
        for doc in (manifest, answers)
    ):
        raise ValueError("Unsupported schema_version")
    if answers.get("manifest_sha256") != hashlib.sha256(payload).hexdigest():
        raise ValueError("Answers do not match the annotation manifest")
    samples = _records(manifest.get("samples"), manifest_path)
    labels = _records(answers.get("annotations"), answers_path)
    if not labels or not labels.keys() <= samples.keys():
        raise ValueError("Expected annotations from this annotation manifest")
    for key, row in labels.items():
        status, label = row.get("status"), row.get("label")
        valid_label = (
            type(label) is int and label in (0, 1)
            if status == "accepted"
            else status in ("uncertain", "unobservable") and label is None
        )
        if (
            not valid_label
            or row.get("lighting") not in LIGHTING
            or row.get("park_id") != samples[key].get("park_id")
        ):
            raise ValueError(f"{key}: invalid annotation")

    journal = []
    observed = set()
    with fiona.open(candidates_path, layer="candidates") as candidates:
        schema, crs = candidates.schema, candidates.crs
        if candidates.driver != "GPKG" or not utm_epsg(crs):
            raise ValueError("Expected candidates GeoPackage in WGS 84 / UTM")
        for feature in candidates:
            properties = dict(feature.properties)
            key = _key(properties)
            if key in samples:
                seed = samples[key]
                if (
                    key in observed
                    or properties["status"] != "pending"
                    or any(
                        seed.get(name) != properties.get(name) for name in SOURCE_FIELDS
                    )
                ):
                    raise ValueError(f"{key}: inconsistent candidate provenance")
                observed.add(key)
            if key in labels:
                row = labels[key]
                properties.update(
                    label=row["label"], status=row["status"], lighting=row["lighting"]
                )
            journal.append({"geometry": feature.geometry, "properties": properties})
    if observed != samples.keys():
        raise ValueError("The GeoPackage does not contain every manifest observation")
    reference = [
        f
        for f in journal
        if _key(f["properties"]) in labels and f["properties"]["status"] == "accepted"
    ]
    if not reference:
        raise ValueError("Expected at least one accepted label")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        target = Path(temp) / "reference.gpkg"
        for layer, records in (("reference", reference), ("annotation_log", journal)):
            with fiona.open(
                target, "w", driver="GPKG", schema=schema, crs=crs, layer=layer
            ) as dst:
                dst.writerecords(records)
        read_points(target)
        output.hardlink_to(target)
    return len(reference)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        count = import_reference(
            args.candidates, args.manifest, args.annotations, args.output
        )
    except (ValueError, TypeError, OSError, fiona.errors.FionaError) as error:
        parser.exit(1, f"{error}\n")
    print(f"{count} accepted labels → {args.output}")


if __name__ == "__main__":
    main()
