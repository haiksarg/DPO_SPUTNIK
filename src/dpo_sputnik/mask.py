import math
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio

from dpo_sputnik.scene import Scene

NO_DATA = 255


def classify_vegetation(
    red: np.ndarray, nir: np.ndarray, valid: np.ndarray, threshold: float
) -> np.ndarray:
    """Classify a window on a shared grid. Invalid input cells become NoData."""
    if not math.isfinite(threshold) or not -1 <= threshold <= 1:
        raise ValueError("NDVI threshold must be a finite value between -1 and 1")
    if red.shape != nir.shape or red.shape != valid.shape:
        raise ValueError("Red, NIR and validity windows must have the same shape")
    red = np.asarray(red, dtype=np.float64)
    nir = np.asarray(nir, dtype=np.float64)
    with np.errstate(over="ignore", invalid="ignore"):
        total = red + nir
    usable = valid & (red >= 0) & (nir >= 0) & np.isfinite(total) & (total > 0)
    mask = np.full(red.shape, NO_DATA, dtype=np.uint8)
    ndvi = (nir[usable] - red[usable]) / total[usable]
    mask[usable] = ndvi >= threshold
    return mask


@contextmanager
def open_scene_rasters(scene: Scene):
    with (
        rasterio.open(scene.red) as red,
        rasterio.open(scene.nir) as nir,
        rasterio.open(scene.valid) as valid,
    ):
        for dataset in (red, nir, valid):
            if dataset.count != 1 or dataset.crs is None:
                raise ValueError(f"{dataset.name}: expected one band with a CRS")
            if (dataset.shape, dataset.transform, dataset.crs) != (
                red.shape,
                red.transform,
                red.crs,
            ):
                raise ValueError(f"{dataset.name}: does not match the red band grid")
        yield red, nir, valid


def write_mask(scene: Scene, threshold: float, output: Path) -> None:
    """Write a complete vegetation GeoTIFF on the input reference grid."""
    if output.resolve() in {
        path.resolve() for path in (scene.red, scene.nir, scene.valid)
    }:
        raise ValueError("Output must be distinct from the scene inputs")
    with open_scene_rasters(scene) as (red, nir, valid):
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as temp:
            target = Path(temp) / "vegetation.tif"
            with rasterio.open(
                target,
                "w",
                driver="GTiff",
                width=red.width,
                height=red.height,
                count=1,
                dtype="uint8",
                crs=red.crs,
                transform=red.transform,
                nodata=NO_DATA,
                compress="deflate",
            ) as result:
                result.update_tags(
                    scene_id=scene.scene_id,
                    acquisition_date=scene.date.isoformat(),
                    ndvi_threshold=str(threshold),
                )
                for _, window in red.block_windows(1):
                    observed = valid.read(1, window=window, masked=True)
                    if not np.isin(observed.compressed(), (0, 1)).all():
                        raise ValueError(
                            f"{valid.name}: expected validity values 0 or 1"
                        )
                    red_values = red.read(1, window=window, masked=True).astype(
                        "float64"
                    )
                    nir_values = nir.read(1, window=window, masked=True).astype(
                        "float64"
                    )
                    mask = classify_vegetation(
                        red_values.filled(np.nan),
                        nir_values.filled(np.nan),
                        (observed == 1).filled(False),
                        threshold,
                    )
                    result.write(mask, 1, window=window)
            target.replace(output)
