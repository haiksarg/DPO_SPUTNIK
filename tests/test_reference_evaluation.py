import json
from datetime import date
from types import SimpleNamespace

import fiona
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin, xy

from dpo_sputnik import reference_evaluation as evaluation

DAYS = ("2022-03-18", "2022-07-19")
GRID = from_origin(560000, 5200100, 10, 10)


@pytest.fixture
def inputs(tmp_path):
    reference = tmp_path / "reference.gpkg"
    schema = {
        "geometry": "Point",
        "properties": {
            "point_id": "str",
            "park_id": "str",
            "date": "str",
            "label": "int",
            "split": "str",
            "lighting": "str",
            "reference_source": "str",
            "reference_date": "str",
        },
    }
    cells = [
        (0, 0, "calibration", "sunlit"),
        (1, 1, "calibration", "sunlit"),
        (10, 1, "evaluation", "sunlit"),
        (11, 0, "evaluation", "sunlit"),
        (12, 0, "evaluation", "shadow"),
        (13, 1, "evaluation", "shadow"),
        (14, 1, "evaluation", "unknown"),
    ]
    with fiona.open(
        reference,
        "w",
        driver="GPKG",
        layer="reference",
        crs="EPSG:32618",
        schema=schema,
    ) as layer:
        for day in DAYS:
            for column, label, split, lighting in cells:
                layer.write(
                    {
                        "geometry": {
                            "type": "Point",
                            "coordinates": xy(GRID, 0, column),
                        },
                        "properties": {
                            "point_id": f"p{column}",
                            "park_id": "test-park",
                            "date": day,
                            "label": label,
                            "split": split,
                            "lighting": lighting,
                            "reference_source": "synthetic",
                            "reference_date": day,
                        },
                    }
                )
    masks = []
    for day, predicted in zip(
        DAYS, ([1, 0, 1, 0, 255], [0, 0, 0, 0, 255]), strict=True
    ):
        mask = tmp_path / f"{day}.tif"
        with rasterio.open(
            mask,
            "w",
            driver="GTiff",
            width=15,
            height=2,
            count=1,
            dtype="uint8",
            nodata=255,
            crs="EPSG:32618",
            transform=GRID,
        ) as dataset:
            values = np.zeros(dataset.shape, dtype=np.uint8)
            values[0, :2] = [1, 0]
            values[0, 10:] = predicted
            dataset.write(values, 1)
            dataset.update_tags(
                acquisition_date=day, scene_id=f"TEST-{day}", ndvi_threshold="0.5"
            )
        masks.append(mask)
    return reference, masks


def cli_args(reference, masks, output):
    return [
        "--reference",
        str(reference),
        "--mask",
        str(masks[0]),
        "--mask",
        str(masks[1]),
        "--output",
        str(output),
    ]


def test_evaluation_matches_confusion_counts_and_error_locations(inputs, tmp_path):
    reference, masks = inputs
    output = tmp_path / "report"
    evaluation.main(cli_args(reference, masks, output))
    report = json.loads((output / "evaluation.json").read_text())
    assert report["ndvi_threshold"] == 0.5
    spring, summer = (report["by_date"][day] for day in DAYS)
    assert (spring["n_reference"], spring["n"], spring["excluded_nodata"]) == (5, 4, 1)
    assert [spring[k] for k in ("tp", "tn", "fp", "fn")] == [1, 1, 1, 1]
    assert spring["precision"] == spring["recall"] == 0.5
    assert spring["iou"] == pytest.approx(1 / 3)
    assert summer["precision"] is None
    assert summer["recall"] == summer["iou"] == 0
    assert spring["limitations"] == ["fewer_than_10_scored"]
    shadow = spring["by_lighting"]["shadow"]
    assert (shadow["n"], shadow["fp"], shadow["fn"]) == (2, 1, 1)
    unknown = spring["by_lighting"]["unknown"]
    assert (unknown["n"], unknown["excluded_nodata"]) == (0, 1)
    assert unknown["iou"] is unknown["precision"] is unknown["recall"] is None
    with fiona.open(output / report["error_map"]) as errors:
        assert errors.crs.to_epsg() == 4326
        assert sorted(
            (e.properties["date"], e.properties["point_id"], e.properties["outcome"])
            for e in errors
        ) == [
            (DAYS[0], "p12", "fp"),
            (DAYS[0], "p13", "fn"),
            (DAYS[1], "p10", "fn"),
            (DAYS[1], "p13", "fn"),
        ]


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        ("missing-class", "both evaluation classes"),
        ("wrong-class", "invalid mask class"),
        ("threshold", "frozen threshold"),
        ("date", "unique scene IDs and reference dates"),
        ("grid", "same grid"),
    ],
)
def test_invalid_evaluation_does_not_publish_partial_results(
    inputs, tmp_path, capsys, defect, message
):
    reference, masks = inputs
    with rasterio.open(masks[1], "r+") as dataset:
        if defect == "grid":
            dataset.transform = from_origin(560010, 5200100, 10, 10)
        elif defect == "date":
            dataset.update_tags(acquisition_date=DAYS[0])
        elif defect == "threshold":
            dataset.update_tags(ndvi_threshold="0.6")
        else:
            values = dataset.read(1)
            if defect == "missing-class":
                values[0, [10, 13, 14]] = 255
            else:
                values[0, 10] = 2
            dataset.write(values, 1)
    output = tmp_path / "report"
    with pytest.raises(SystemExit) as exc:
        evaluation.main(cli_args(reference, masks, output))
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    assert not output.exists()


def test_pipeline_stage_checks_scene_identity_and_frozen_threshold(inputs, tmp_path):
    reference, masks = inputs
    context = SimpleNamespace(
        scenes=[
            SimpleNamespace(
                scene_id=f"TEST-{day}", date=date.fromisoformat(day), red=mask
            )
            for day, mask in zip(DAYS, masks, strict=True)
        ],
        config=SimpleNamespace(reference=reference, threshold=0.5),
        masks=masks,
        output=tmp_path / "pipeline",
    )
    context.output.mkdir()
    evaluation.run(context)
    repeat = tmp_path / "repeat"
    evaluation.main(cli_args(reference, masks, repeat))
    for filename in ("evaluation.json", "evaluation_errors.geojson"):
        assert (context.output / filename).read_bytes() == (
            repeat / filename
        ).read_bytes()

    context.config.threshold = 0.9
    with pytest.raises(ValueError, match="frozen threshold"):
        evaluation.run(context)
    context.config.threshold = 0.5
    context.scenes[0].scene_id = "other-scene"
    with pytest.raises(ValueError, match="configured scene"):
        evaluation.run(context)
