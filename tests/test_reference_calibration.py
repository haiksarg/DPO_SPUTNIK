import hashlib
import json

import fiona
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from dpo_sputnik.reference_calibration import calibrate, main


@pytest.fixture
def calibration_inputs(tmp_path):
    dates = ("2022-03-18", "2022-07-19")
    transform = from_origin(557000, 5234000, 10, 10)
    manifests = []
    for day in dates:
        folder = tmp_path / day
        folder.mkdir()
        red = np.ones(22, dtype="float32")
        nir = np.full(22, 3, dtype="float32")
        valid = np.ones(22, dtype="uint8")
        if day == dates[0]:
            nir[3], nir[5] = 1.5, 1
            valid[6], nir[7] = 0, -999
            red[8], nir[8] = 0, 0
        else:
            nir[1] = 1.5
        for name, array in (("red", red), ("nir", nir), ("valid", valid)):
            with rasterio.open(
                folder / f"{name}.tif",
                "w",
                driver="GTiff",
                dtype=array.dtype,
                width=22,
                height=1,
                count=1,
                crs="EPSG:32618",
                transform=transform,
                nodata=255 if name == "valid" else -999,
            ) as band:
                band.write(array.reshape(1, -1), 1)
        path = folder / "scene.json"
        path.write_text(
            json.dumps(
                {
                    "scene_id": day,
                    "date": day,
                    "red": "red.tif",
                    "nir": "nir.tif",
                    "valid": "valid.tif",
                }
            ),
            encoding="utf-8",
        )
        manifests.append(path)

    def write_reference(path, swap_holdout=False):
        fields = {
            "point_id": "str",
            "park_id": "str",
            "date": "str",
            "label": "int",
            "split": "str",
            "reference_source": "str",
            "reference_date": "str",
            "lighting": "str",
        }
        with fiona.open(
            path,
            "w",
            driver="GPKG",
            layer="reference",
            crs="EPSG:32618",
            schema={"geometry": "Point", "properties": fields},
        ) as layer:
            for day in dates:
                calibration = [1, 1, 1, 1, 1, 0, 1, 0, 1] if day == dates[0] else [1, 0]
                holdout = [(20, int(swap_holdout)), (21, int(not swap_holdout))]
                for col, label in [*enumerate(calibration), *holdout]:
                    layer.write(
                        {
                            "geometry": {
                                "type": "Point",
                                "coordinates": rasterio.transform.xy(transform, 0, col),
                            },
                            "properties": {
                                "point_id": f"p{col}",
                                "park_id": "park",
                                "date": day,
                                "label": label,
                                "split": "calibration" if col < 20 else "evaluation",
                                "reference_source": "synthetic",
                                "reference_date": day,
                                "lighting": "sunlit",
                            },
                        }
                    )
        return path

    return manifests, write_reference


def test_selects_pooled_iou_excludes_invalid_and_holdout(calibration_inputs, tmp_path):
    manifests, write_reference = calibration_inputs
    reference = write_reference(tmp_path / "reference.gpkg")
    output = tmp_path / "reports" / "calibration.json"
    main(
        [
            "--reference",
            str(reference),
            "--scene",
            str(manifests[0]),
            "--scene",
            str(manifests[1]),
            "--thresholds",
            "0.5",
            "0.2",
            "0.1",
            "--output",
            str(output),
        ]
    )
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["selected_threshold"] == 0.1
    assert report["by_date"] == {
        "2022-03-18": {"n_calibration": 9, "n_usable": 6, "n_nodata": 3},
        "2022-07-19": {"n_calibration": 2, "n_usable": 2, "n_nodata": 0},
    }
    # A macro-average over the two dates would pick 0.5 instead.
    assert report["candidates"] == [
        {"threshold": t, "tp": 6, "tn": 1, "fp": 1, "fn": 0, "iou": 6 / 7}
        for t in (0.1, 0.2)
    ] + [{"threshold": 0.5, "tp": 5, "tn": 2, "fp": 0, "fn": 1, "iou": 5 / 6}]
    swapped = write_reference(tmp_path / "swapped.gpkg", swap_holdout=True)
    other = calibrate(swapped, manifests, [0.1, 0.2, 0.5])
    assert other["candidates"] == report["candidates"]
    assert other["selected_threshold"] == report["selected_threshold"]
    assert (
        report["inputs"]["reference_sha256"]
        == hashlib.sha256(reference.read_bytes()).hexdigest()
    )
    summer_red = manifests[0].parent / "red.tif"
    assert report["inputs"]["scenes"]["2022-03-18"]["band_sha256"]["red"][
        "red.tif"
    ] == (hashlib.sha256(summer_red.read_bytes()).hexdigest())


@pytest.mark.parametrize(
    "failure", ["one-date", "unusable-date", "bad-validity", "grid"]
)
def test_rejects_invalid_calibration_inputs(calibration_inputs, tmp_path, failure):
    manifests, write_reference = calibration_inputs
    reference = write_reference(tmp_path / "reference.gpkg")
    if failure == "one-date":
        manifests[1] = manifests[0]
    elif failure == "grid":
        with rasterio.open(manifests[1].parent / "nir.tif", "r+") as data:
            data.transform = from_origin(557010, 5234000, 10, 10)
    else:
        with rasterio.open(manifests[1].parent / "valid.tif", "r+") as data:
            value = 0 if failure == "unusable-date" else 4
            data.write(np.full((1, 22), value, dtype="uint8"), 1)
    with pytest.raises(ValueError):
        calibrate(reference, manifests, [0.2])
