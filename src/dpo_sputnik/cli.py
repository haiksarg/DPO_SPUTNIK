import argparse
from pathlib import Path

from rasterio.errors import RasterioError

from dpo_sputnik.comparison import compare_results
from dpo_sputnik.mask import write_mask
from dpo_sputnik.pipeline import run_project
from dpo_sputnik.provenance import write_json
from dpo_sputnik.public_inputs import fetch_inputs
from dpo_sputnik.release import build_manifest, verify_manifest
from dpo_sputnik.scene import Scene


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Urban park vegetation analysis")
    commands = parser.add_subparsers(dest="command", required=True)
    mask = commands.add_parser("mask", help="Build a vegetation GeoTIFF for a scene")
    mask.add_argument("--scene", type=Path, required=True, help="Path to scene.json")
    mask.add_argument("--threshold", type=float, required=True)
    mask.add_argument("--output", type=Path, required=True)
    run = commands.add_parser("run", help="Run the analysis for both dates")
    run.add_argument("--config", type=Path, required=True)
    run.add_argument("--run-dir", type=Path, required=True, help="A new run directory")
    fetch = commands.add_parser(
        "fetch-inputs", help="Download and verify public inputs"
    )
    fetch.add_argument("--manifest", type=Path, required=True)
    fetch.add_argument("--destination", type=Path, required=True)
    compare = commands.add_parser(
        "compare", help="Compare two independently produced runs"
    )
    compare.add_argument("--expected", type=Path, required=True)
    compare.add_argument("--actual", type=Path, required=True)
    compare.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Comparison JSON outside the result directories",
    )
    release = commands.add_parser(
        "manifest", help="Build and verify a release manifest"
    )
    release_commands = release.add_subparsers(dest="action", required=True)
    build = release_commands.add_parser("build")
    build.add_argument("--package", type=Path, required=True)
    for option in ("tag", "prepared-by", "report", "slides", "demo"):
        build.add_argument(f"--{option}", required=True)
    build.add_argument("--review", help="Review JSON path relative to the package")
    verify = release_commands.add_parser("verify")
    verify.add_argument("--package", type=Path, required=True)
    verify.add_argument("--require-reviewed", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "mask":
            scene = Scene.from_manifest(args.scene)
            if args.output.resolve() == args.scene.resolve():
                raise ValueError("Output must be distinct from scene.json")
            write_mask(scene, args.threshold, args.output)
        elif args.command == "run":
            print(run_project(args.config, args.run_dir))
        elif args.command == "fetch-inputs":
            print(fetch_inputs(args.manifest, args.destination))
        elif args.command == "compare":
            if any(
                args.output.resolve().is_relative_to(path.resolve())
                for path in (args.expected, args.actual)
            ):
                raise ValueError("Write the comparison outside both result directories")
            comparison = compare_results(args.expected, args.actual)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            write_json(args.output, comparison)
            if not comparison["passed"]:
                raise ValueError(f"Runs differ. Report: {args.output}")
            print(args.output)
        elif args.action == "build":
            print(
                build_manifest(
                    args.package,
                    tag=args.tag,
                    prepared_by=args.prepared_by,
                    report=args.report,
                    slides=args.slides,
                    demo=args.demo,
                    review=args.review,
                )
            )
        else:
            manifest = verify_manifest(
                args.package, require_reviewed=args.require_reviewed
            )
            print(f"{manifest['tag']}: {manifest['status']}")
    except (KeyError, OSError, RasterioError, TypeError, ValueError) as error:
        parser.error(str(error))
