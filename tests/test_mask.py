import json

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from dpo_sputnik.cli import main
from dpo_sputnik.mask import classify_vegetation


@pytest.fixture
def scene_manifest(tmp_path):
    profile = {
        "driver": "GTiff",
        "width": 4,
        "height": 2,
        "count": 1,
        "crs": "EPSG:32618",
        "transform": from_origin(557000, 5234000, 10, 10),
    }

    def write_band(name, values, dtype="float32", nodata=None, **changes):
        band_profile = dict(profile, dtype=dtype, nodata=nodata, **changes)
        with rasterio.open(tmp_path / f"{name}.tif", "w", **band_profile) as dataset:
            dataset.write(np.array(values, dtype=dtype), 1)

    write_band("red", [[1, 1, 0, 1], [1, -999, -1, 1]], nodata=-999)
    write_band("nir", [[3, 1, 0, 3], [3, 3, 3, 3]], nodata=-999)
    write_band("valid", [[1, 1, 1, 0], [1, 1, 1, 255]], dtype="uint8", nodata=255)
    path = tmp_path / "scene.json"
    path.write_text(
        json.dumps(
            {
                "scene_id": "TEST_SCENE",
                "date": "2022-03-18",
                "red": "red.tif",
                "nir": "nir.tif",
                "valid": "valid.tif",
            }
        ),
        encoding="utf-8",
    )
    return path


def test_cli_writes_mask_with_nodata_and_source_metadata(scene_manifest, tmp_path):
    output = tmp_path / "run" / "mask.tif"
    main(
        [
            "mask",
            "--scene",
            str(scene_manifest),
            "--threshold",
            "0.5",
            "--output",
            str(output),
        ]
    )

    with rasterio.open(output) as mask, rasterio.open(tmp_path / "red.tif") as red:
        assert mask.transform == red.transform
        assert mask.crs == red.crs
        assert mask.nodata == 255
        assert mask.dtypes == ("uint8",)
        assert mask.tags()["scene_id"] == "TEST_SCENE"
        assert mask.tags()["acquisition_date"] == "2022-03-18"
        assert mask.tags()["ndvi_threshold"] == "0.5"
        assert mask.read(1).tolist() == [[1, 0, 255, 255], [1, 255, 255, 255]]


@pytest.mark.parametrize("failure", ["grid", "scl-code", "missing-input"])
def test_cli_rejects_bad_input_without_publishing_a_mask(
    scene_manifest, tmp_path, capsys, failure
):
    validity = tmp_path / "valid.tif"
    if failure == "grid":
        with rasterio.open(validity, "r+") as dataset:
            dataset.transform = from_origin(557010, 5234000, 10, 10)
        expected = "does not match"
    elif failure == "scl-code":
        with rasterio.open(validity, "r+") as dataset:
            data = dataset.read(1)
            data[1, 0] = 4
            dataset.write(data, 1)
        expected = "expected validity values 0 or 1"
    else:
        validity.unlink()
        expected = "valid.tif"
    output = tmp_path / "run" / "mask.tif"

    with pytest.raises(SystemExit) as exit_error:
        main(
            [
                "mask",
                "--scene",
                str(scene_manifest),
                "--threshold",
                "0.5",
                "--output",
                str(output),
            ]
        )

    assert exit_error.value.code == 2
    assert expected in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("threshold", [float("nan"), float("inf"), -1.01, 1.01])
def test_ndvi_rejects_invalid_threshold(threshold):
    with pytest.raises(ValueError, match="NDVI threshold"):
        classify_vegetation(
            np.ones((1, 1)), np.ones((1, 1)), np.ones((1, 1), dtype=bool), threshold
        )
