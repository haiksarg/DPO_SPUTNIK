import json
import re
from pathlib import Path

from dpo_sputnik.pipeline import result_files
from dpo_sputnik.project import SEASONS
from dpo_sputnik.provenance import file_record, write_json

MANIFEST_NAME = "release-manifest.json"


def _read_object(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{path.name}: expected a JSON object")
    return data


def _assets(package: Path) -> dict:
    assets = {}
    for path in sorted(package.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Package must not contain symlinks: {path.name}")
        if path.is_file() and path != package / MANIFEST_NAME:
            assets[path.relative_to(package).as_posix()] = file_record(path)
    return assets


def _release_record(
    package: Path, tag: str, prepared_by: str, materials: dict, review_path: str | None
) -> dict:
    if not re.fullmatch(r"v\d+\.\d+(?:\.\d+)?(?:-[A-Za-z0-9.-]+)?", tag):
        raise ValueError("Expected a release tag such as v1.0 or v1.0-rc.1")
    if not prepared_by.strip():
        raise ValueError("Expected the GitHub login of the release author")
    assets = _assets(package)
    run = _read_object(package / "run.json")
    if run.get("status") != "passed":
        raise ValueError("Release requires a successful full run")
    outputs = run.get("outputs", {})
    results = result_files(tuple(run["parameters"].get("periods", SEASONS)))
    if not isinstance(outputs, dict) or any(
        name not in assets or outputs.get(name) != assets[name] for name in results
    ):
        raise ValueError("Package outputs differ from the successful run report")
    if (
        set(materials) != {"report", "slides", "demo"}
        or len(set(materials.values())) != 3
    ):
        raise ValueError("Specify distinct report, slides and demonstration files")
    for name in materials.values():
        if name in (*results, "run.json") or not assets.get(name, {}).get("size_bytes"):
            raise ValueError(f"Missing, empty or invalid material: {name}")
    environment = run.get("environment", {})
    commit = environment.get("git_commit")
    reviewed = None
    if review_path is not None:
        if review_path not in assets or review_path in materials.values():
            raise ValueError("Review must be a separate file inside the package")
        review = _read_object(package / review_path)
        reviewer = review.get("reviewed_by")
        if (
            not isinstance(reviewer, str)
            or not reviewer.strip()
            or reviewer.strip().casefold() == prepared_by.strip().casefold()
            or review.get("result") != "matched"
            or review.get("commit") != commit
            or not isinstance(commit, str)
            or not re.fullmatch(r"[a-f0-9]{40}", commit)
            or environment.get("git_dirty") is not False
            or not isinstance(review.get("evidence"), str)
            or not review["evidence"].strip()
            or not isinstance(review.get("ci_url"), str)
            or not review["ci_url"].strip()
        ):
            raise ValueError(
                "Review must confirm a clean source commit independently and cite evidence and CI"
            )
        reviewed = {
            "file": review_path,
            **{
                key: review[key]
                for key in ("reviewed_by", "result", "evidence", "ci_url")
            },
        }
    return {
        "schema_version": 1,
        "tag": tag,
        "prepared_by": prepared_by,
        "status": "reviewed" if reviewed else "candidate",
        "source_commit": commit,
        "run_id": run.get("run_id"),
        "inputs": run["inputs"],
        "parameters": run["parameters"],
        "materials": materials,
        "review": reviewed,
        "files": assets,
    }


def build_manifest(
    package: Path,
    *,
    tag: str,
    prepared_by: str,
    report: str,
    slides: str,
    demo: str,
    review: str | None = None,
) -> Path:
    materials = {"report": report, "slides": slides, "demo": demo}
    payload = _release_record(package, tag, prepared_by, materials, review)
    path = package / MANIFEST_NAME
    write_json(path, payload)
    return path


def verify_manifest(package: Path, *, require_reviewed: bool = False) -> dict:
    manifest = _read_object(package / MANIFEST_NAME)
    try:
        review = manifest["review"]
        expected = _release_record(
            package,
            manifest["tag"],
            manifest["prepared_by"],
            manifest["materials"],
            review["file"] if review is not None else None,
        )
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Invalid release manifest") from error
    if manifest != expected:
        raise ValueError("Release manifest differs from the package or its provenance")
    if require_reviewed and expected["status"] != "reviewed":
        raise ValueError("Release still requires independent reproduction")
    return manifest
