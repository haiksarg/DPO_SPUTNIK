import csv
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter

import psutil

from dpo_sputnik.mask import write_mask
from dpo_sputnik.project import (
    SEASONS,
    Project,
    mask_filenames,
    season_columns,
    validate_inputs,
)
from dpo_sputnik.provenance import environment, file_record, write_json
from dpo_sputnik.scene import Scene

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
STATISTICS_FILES = (
    "park_vegetation.csv",
    "season_comparison.csv",
    "parks.qgz",
    "map.png",
)
EVALUATION_FILE = "evaluation.json"
RSS_INTERVAL_SECONDS = 0.02


@dataclass(frozen=True)
class StageContext:
    config: Project
    scenes: tuple[Scene, Scene]
    masks: tuple[Path, Path]
    output: Path


def _input_records(config: Path, project: Project, scenes: tuple[Scene, Scene]) -> dict:
    return {
        "config": file_record(config),
        "parks": file_record(project.parks),
        "reference": file_record(project.reference),
        "scenes": {
            season: {
                "scene_id": scene.scene_id,
                "date": scene.date.isoformat(),
                "manifest": file_record(manifest),
                "red": file_record(scene.red),
                "nir": file_record(scene.nir),
                "valid": file_record(scene.valid),
                "rgb": file_record(scene.rgb),
            }
            for season, scene, manifest in zip(
                project.periods, scenes, project.manifests, strict=True
            )
        },
    }


def _stage(name: str, context: StageContext) -> None:
    module = import_module(name)
    entry_point = getattr(module, "run", None)
    if not callable(entry_point):
        raise TypeError(f"{name}: expected a run(context) entry point")
    entry_point(context)


def _csv_keys(
    path: Path, fields: tuple[str, ...], keys: tuple[str, ...]
) -> list[tuple]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or not set(fields).issubset(reader.fieldnames):
            raise ValueError(f"{path.name}: required columns are {', '.join(fields)}")
        rows = list(reader)
    if any(any(record[field] is None for field in fields) for record in rows):
        raise ValueError(f"{path.name}: incomplete record")
    return [tuple(row[key] for key in keys) for row in rows]


def result_files(periods: tuple[str, str]) -> tuple[str, ...]:
    return mask_filenames(periods) + STATISTICS_FILES + (EVALUATION_FILE,)


def _check_outputs(context: StageContext, park_ids: set[str]) -> None:
    for name in result_files(context.config.periods):
        path = context.output / name
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Missing or empty output: {name}")
    summer, autumn = (scene.date.isoformat() for scene in context.scenes)
    expected = {
        (park, scene.date.isoformat(), scene.scene_id)
        for park in park_ids
        for scene in context.scenes
    }
    actual = _csv_keys(
        context.output / STATISTICS_FILES[0],
        PARK_COLUMNS,
        ("park_id", "date", "scene_id"),
    )
    if len(actual) != 8 or set(actual) != expected:
        raise ValueError(
            "park_vegetation.csv: expected all eight park/scene combinations"
        )
    actual = _csv_keys(
        context.output / STATISTICS_FILES[1],
        season_columns(context.config.periods),
        ("park_id", *(f"{period}_date" for period in context.config.periods)),
    )
    if len(actual) != 4 or set(actual) != {(park, summer, autumn) for park in park_ids}:
        raise ValueError(
            "season_comparison.csv: expected all four parks and the configured pair"
        )
    data = json.loads((context.output / EVALUATION_FILE).read_text(encoding="utf-8"))
    groups = data.get("by_date") if isinstance(data, dict) else None
    if not isinstance(groups, dict) or set(groups) != {summer, autumn}:
        raise ValueError("evaluation.json: expected evaluation for both dates")
    for day, group in groups.items():
        if not isinstance(group, dict) or any(
            type(group.get(key)) is not int or group[key] < 0
            for key in ("tp", "tn", "fp", "fn")
        ):
            raise ValueError(f"evaluation.json: invalid confusion counts for {day}")
        if group["tp"] + group["fn"] == 0 or group["tn"] + group["fp"] == 0:
            raise ValueError(
                f"evaluation.json: both control classes are required for {day}"
            )


def run_project(config_path: Path, run_dir: Path) -> Path:
    run_dir.mkdir(parents=True, exist_ok=False)
    start = perf_counter()
    report = {
        "schema_version": 1,
        "run_id": run_dir.name,
        "started_at": datetime.now(UTC).isoformat(),
        "stages": [],
    }
    stage_started = start
    stage_name = "validate"
    process = psutil.Process()
    stop = Event()
    peak_rss = process.memory_info().rss

    def sample_memory():
        nonlocal peak_rss
        while not stop.wait(RSS_INTERVAL_SECONDS):
            peak_rss = max(peak_rss, process.memory_info().rss)

    def record_stage(status):
        report["stages"].append(
            {
                "name": stage_name,
                "status": status,
                "seconds": perf_counter() - stage_started,
            }
        )

    def advance(next_stage):
        nonlocal stage_started, stage_name
        record_stage("passed")
        stage_name = next_stage
        stage_started = perf_counter()

    def finish_measurement():
        stop.set()
        sampler.join()
        report["seconds"] = perf_counter() - start
        report["peak_rss_bytes"] = max(peak_rss, process.memory_info().rss)
        report["rss_sampling_interval_seconds"] = RSS_INTERVAL_SECONDS

    sampler = Thread(target=sample_memory, daemon=True)
    sampler.start()
    try:
        report["environment"] = environment()
        project = Project.read(config_path)
        scenes, park_ids = validate_inputs(project)
        report["inputs"] = _input_records(config_path, project, scenes)
        report["parameters"] = {
            "ndvi_threshold": project.threshold,
            "min_coverage_pct": project.min_coverage_pct,
            "crs": f"EPSG:{project.epsg}",
            "periods": list(project.periods),
            "resolution_m": 10,
            "statistics_module": project.statistics_module,
            "evaluation_module": project.evaluation_module,
        }
        with TemporaryDirectory(dir=run_dir) as temporary:
            output = Path(temporary)
            first_mask, last_mask = mask_filenames(project.periods)
            masks = (output / first_mask, output / last_mask)
            context = StageContext(project, scenes, masks, output)
            advance("mask")
            for scene, path in zip(scenes, masks, strict=True):
                write_mask(scene, project.threshold, path)
            advance("statistics")
            _stage(project.statistics_module, context)
            advance("evaluation")
            _stage(project.evaluation_module, context)
            advance("export")
            _check_outputs(context, park_ids)
            if _input_records(config_path, project, scenes) != report["inputs"]:
                raise ValueError("Project inputs changed during the run")
            report["outputs"] = {
                name: file_record(output / name)
                for name in result_files(project.periods)
            }
            finish_measurement()
            report["status"] = "passed"
            record_stage("passed")
            write_json(output / "run.json", report)
            return output.replace(run_dir / "results")
    except (Exception, KeyboardInterrupt) as error:
        finish_measurement()
        if report["stages"] and report["stages"][-1]["name"] == stage_name:
            report["stages"].pop()
        record_stage("failed")
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        write_json(run_dir / "run.json", report)
        raise ValueError(
            f"{stage_name}: {error}. Report: {run_dir / 'run.json'}"
        ) from error
