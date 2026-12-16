"""Draw the annotation frame from park polygons and grid metadata before seeing NDVI."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import fiona
import numpy as np
import rasterio
from rasterio.errors import WindowError
from rasterio.features import geometry_mask, geometry_window

from dpo_sputnik.reference_points import BLOCK_METRES, block_key, grid_key, utm_epsg
from dpo_sputnik.scene import Scene

# The shipped NYC reference used this seed. Preserve point IDs and block assignments.
_SAMPLING_SEED = "rostov-v1"


def _rank(*parts):
    return sha256("|".join(map(str, (_SAMPLING_SEED, *parts))).encode("utf-8")).digest()


def _draw(geometry, grid, counts):
    try:
        window = geometry_window(grid, [geometry], boundless=True)
    except WindowError as error:
        raise ValueError("Empty park window") from error
    if (
        window.row_off < 0
        or window.col_off < 0
        or window.row_off + window.height > grid.height
        or window.col_off + window.width > grid.width
    ):
        raise ValueError("Park extends outside the input grid")
    inside = geometry_mask(
        [geometry],
        (int(window.height), int(window.width)),
        grid.window_transform(window),
        invert=True,
    )
    groups = {"calibration": defaultdict(list), "evaluation": defaultdict(list)}
    for row, col in zip(*np.nonzero(inside), strict=True):
        row, col = int(window.row_off + row), int(window.col_off + col)
        x, y = grid.xy(row, col)
        block = block_key(x, y)
        # One unused 10 m rim around block edges separates the two samples.
        if (
            min(
                x % BLOCK_METRES,
                y % BLOCK_METRES,
                BLOCK_METRES - x % BLOCK_METRES,
                BLOCK_METRES - y % BLOCK_METRES,
            )
            < 10
        ):
            continue
        split = (
            "calibration" if int.from_bytes(_rank(*block)) % 3 == 0 else "evaluation"
        )
        groups[split][block].append((row, col))

    for split, blocks in groups.items():
        if not blocks:
            raise ValueError(f"No eligible {split} block in park")
        # First visit every block once, then take a second centre per block, etc.
        ranked = sorted(
            (index, _rank(*block), row, col)
            for block, cells in blocks.items()
            for index, (row, col) in enumerate(
                sorted(cells, key=lambda cell: _rank(*cell))
            )
        )
        for _, _, row, col in ranked[: counts[split]]:
            yield split, row, col


def draw_sample(parks: Path, manifests, output: Path, calibration=12, evaluation=24):
    if min(calibration, evaluation) < 1:
        raise ValueError("Sample sizes must be positive")
    if len(manifests) != 2:
        raise ValueError("Supply the two scene manifests in date order")
    if output.exists():
        raise FileExistsError(output)
    scenes = [Scene.from_manifest(path) for path in manifests]
    if scenes[0].date >= scenes[1].date or scenes[0].scene_id == scenes[1].scene_id:
        raise ValueError("Expected distinct scenes in date order")
    schema = {
        "geometry": "Point",
        "properties": {
            "point_id": "str",
            "park_id": "str",
            "date": "str",
            "label": "int",
            "split": "str",
            "reference_source": "str",
            "reference_date": "str",
            "lighting": "str",
            "scl_valid": "int",
            "status": "str",
            "note": "str",
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        bands = [stack.enter_context(rasterio.open(scene.red)) for scene in scenes]
        valid = [stack.enter_context(rasterio.open(scene.valid)) for scene in scenes]
        if (
            any(b.count != 1 for b in bands + valid)
            or len({grid_key(b) for b in bands + valid}) != 1
        ):
            raise ValueError(
                "Scenes and validity rasters must share a single-band 10 m grid"
            )
        zones = stack.enter_context(fiona.open(parks, layer="parks"))
        if zones.driver != "GPKG" or utm_epsg(zones.crs) != utm_epsg(bands[0].crs):
            raise ValueError("Expected parks GeoPackage in the CRS of the scene grid")
        if "park_id" not in zones.schema["properties"]:
            raise ValueError("Missing park_id")
        if len(zones) != 4:
            raise ValueError("Expected four parks")
        seen_parks, seen_cells = set(), set()
        with TemporaryDirectory(dir=output.parent) as temp:
            path = Path(temp) / "candidates.gpkg"
            with fiona.open(
                path,
                "w",
                driver="GPKG",
                layer="candidates",
                crs=zones.crs,
                schema=schema,
            ) as candidates:
                for zone in sorted(zones, key=lambda z: str(z.properties["park_id"])):
                    park = zone.properties["park_id"]
                    if (
                        not isinstance(park, str)
                        or not park.strip()
                        or park in seen_parks
                    ):
                        raise ValueError(f"Missing or duplicate park ID {park!r}")
                    seen_parks.add(park)
                    if zone.geometry is None or zone.geometry.type not in (
                        "Polygon",
                        "MultiPolygon",
                    ):
                        raise ValueError(f"{park}: expected a park polygon")
                    cells = list(
                        _draw(
                            zone.geometry,
                            bands[0],
                            {"calibration": calibration, "evaluation": evaluation},
                        )
                    )
                    centres = [bands[0].xy(row, col) for _, row, col in cells]
                    quality = [
                        list(b.sample(centres, indexes=1, masked=True)) for b in valid
                    ]
                    for i, (split, row, col) in enumerate(cells):
                        if (row, col) in seen_cells:
                            raise ValueError(
                                "A sampled centre belongs to overlapping parks"
                            )
                        seen_cells.add((row, col))
                        for scene, values in zip(scenes, quality, strict=True):
                            value = values[i][0]
                            if np.ma.is_masked(value):
                                flag = None
                            elif value in (0, 1):
                                flag = int(value)
                            else:
                                raise ValueError(
                                    f"{scene.scene_id}: invalid quality code {value}"
                                )
                            candidates.write(
                                {
                                    "geometry": {
                                        "type": "Point",
                                        "coordinates": centres[i],
                                    },
                                    "properties": {
                                        "point_id": f"{park}-{row}-{col}",
                                        "park_id": park,
                                        "date": scene.date.isoformat(),
                                        "label": None,
                                        "split": split,
                                        "reference_source": None,
                                        "reference_date": None,
                                        "lighting": None,
                                        "scl_valid": flag,
                                        "status": "pending",
                                        "note": None,
                                    },
                                }
                            )
            output.hardlink_to(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parks", type=Path, required=True)
    parser.add_argument("--scene", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--calibration", type=int, default=12, help="centres per park, maximum"
    )
    parser.add_argument(
        "--evaluation", type=int, default=24, help="centres per park, maximum"
    )
    args = parser.parse_args()
    draw_sample(args.parks, args.scene, args.output, args.calibration, args.evaluation)


if __name__ == "__main__":
    main()
