import json
from dataclasses import replace
from pathlib import Path

import fiona
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from dpo_sputnik.reference_points import block_key, locate, read_points
from dpo_sputnik.reference_sample import draw_sample


@pytest.fixture(params=["EPSG:32618", "EPSG:32619"])
def sample_inputs(tmp_path, request):
    crs = request.param
    parks = tmp_path / "parks.gpkg"
    left, top = 558000, 5234000
    with fiona.open(
        parks,
        "w",
        driver="GPKG",
        layer="parks",
        crs=crs,
        schema={"geometry": "Polygon", "properties": {"park_id": "str"}},
    ) as layer:
        for i in range(4):
            x = left + i * 500
            corners = [
                (x, top),
                (x + 480, top),
                (x + 480, top - 480),
                (x, top - 480),
                (x, top),
            ]
            layer.write(
                {
                    "geometry": {"type": "Polygon", "coordinates": [corners]},
                    "properties": {"park_id": f"p{i}"},
                }
            )
    manifests = []
    for day, quality in (("2022-03-18", 1), ("2022-07-19", 0)):
        folder = tmp_path / day
        folder.mkdir()
        for name, value in (("red", 1), ("valid", quality)):
            with rasterio.open(
                folder / f"{name}.tif",
                "w",
                driver="GTiff",
                count=1,
                dtype="uint8",
                width=200,
                height=50,
                crs=crs,
                transform=from_origin(left, top, 10, 10),
                nodata=255,
            ) as band:
                band.write(np.full(band.shape, value, dtype=np.uint8), 1)
        manifest = folder / "scene.json"
        # The sampler must not need NIR or read predictions to construct its frame.
        manifest.write_text(
            json.dumps(
                {
                    "scene_id": day,
                    "date": day,
                    "red": "red.tif",
                    "nir": "unopened.tif",
                    "valid": "valid.tif",
                }
            )
        )
        manifests.append(manifest)
    return parks, manifests


def test_blind_frame_and_labels(sample_inputs, tmp_path):
    parks, scenes = sample_inputs
    candidates = tmp_path / "candidates.gpkg"
    draw_sample(parks, scenes, candidates)
    with pytest.raises(FileExistsError):
        draw_sample(parks, scenes, candidates)
    second = tmp_path / "replica.gpkg"
    draw_sample(parks, scenes, second)
    with (
        fiona.open(candidates, layer="candidates") as layer,
        fiona.open(second, layer="candidates") as other,
    ):
        records = list(layer)
        assert [f.properties for f in records] == [f.properties for f in other]
        assert [f.geometry for f in records] == [f.geometry for f in other]
        assert len(records) == 4 * (12 + 24) * 2
        assigned = {}
        for record in records:
            props = record.properties
            key = block_key(*record.geometry.coordinates)
            assert assigned.setdefault(key, props["split"]) == props["split"]
            assert props["label"] is None and props["status"] == "pending"
            assert props["scl_valid"] == int(props["date"] == "2022-03-18")
        reference = tmp_path / "reference.gpkg"
        with fiona.open(
            reference,
            "w",
            driver="GPKG",
            layer="reference",
            crs=layer.crs,
            schema=layer.schema,
        ) as labels:
            for index, record in enumerate(records):
                props = dict(record.properties)
                props.update(
                    label=1,
                    reference_source="synthetic",
                    reference_date="2022-03-16/2022-03-30"
                    if index == 0
                    else props["date"],
                    status="accepted",
                )
                labels.write({"geometry": record.geometry, "properties": props})
    pts = read_points(reference)
    assert len(pts) == len(records)
    assert sum(pt.reference_date == "2022-03-16/2022-03-30" for pt in pts) == 1
    assert all(pt.lighting == "unknown" for pt in pts)
    with rasterio.open(Path(scenes[0]).parent / "red.tif") as grid:
        assert len(locate(pts, grid)) == len(pts)
        with pytest.raises(ValueError, match="pixel centre"):
            locate([replace(pts[0], x=pts[0].x + 1)], grid)


def test_rejects_spatial_leakage_across_dates(tmp_path):
    props = {
        "point_id": "a",
        "park_id": "park",
        "date": "2022-03-18",
        "label": 1,
        "split": "calibration",
        "reference_source": "synthetic",
        "reference_date": "2022-03-18",
    }
    path = tmp_path / "reference.gpkg"
    with fiona.open(
        path,
        "w",
        driver="GPKG",
        layer="reference",
        crs="EPSG:32618",
        schema={
            "geometry": "Point",
            "properties": {name: "int" if name == "label" else "str" for name in props},
        },
    ) as dst:
        dst.write(
            {
                "geometry": {"type": "Point", "coordinates": (558015, 5234015)},
                "properties": props,
            }
        )
        props.update(
            point_id="b",
            date="2022-07-19",
            split="evaluation",
            reference_date="2022-07-19",
        )
        dst.write(
            {
                "geometry": {"type": "Point", "coordinates": (558025, 5234025)},
                "properties": props,
            }
        )
    with pytest.raises(ValueError, match="both splits"):
        read_points(path)
