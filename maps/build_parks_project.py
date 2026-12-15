"""QGIS project with park boundaries, RGB and vegetation masks for both dates (issue #3).

Run as a Processing script so the project is built without manual steps:

    qgis_process run maps/build_parks_project.py -- \
        PARKS=NYC-Data/data/parks.gpkg \
        SPRING_SCENE=NYC-Data/data/scenes/2022-03-18/scene.json \
        SUMMER_SCENE=NYC-Data/data/scenes/2022-07-19/scene.json \
        SPRING_MASK=runs/nyc/vegetation_spring.tif \
        SUMMER_MASK=runs/nyc/vegetation_summer.tif \
        OUTPUT=runs/nyc/parks.qgz

The project stores relative paths. The map is exported from its layout with
``qgis_process run native:printlayouttoimage`` with GEOREFERENCE=false
(see docs/statistics.md).
"""

import json
from pathlib import Path

from osgeo import gdal
from qgis.core import (
    Qgis,
    QgsFillSymbol,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemPage,
    QgsLayoutItemScaleBar,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsLegendRenderer,
    QgsLegendStyle,
    QgsMapLayerLegendUtils,
    QgsMapThemeCollection,
    QgsPalettedRasterRenderer,
    QgsPalLayerSettings,
    QgsPrintLayout,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingParameterFile,
    QgsProcessingParameterFileDestination,
    QgsProject,
    QgsRasterLayer,
    QgsReferencedRectangle,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtGui import QColor, QFont

LAYOUT = "Парки NYC"
# Mask codes from the data contract: 1 vegetation, 0 observed background, 255 NoData.
MASK_CLASSES = (
    (1, "#2e7d32", "растительность (1)"),
    (0, "#e8dcb5", "без растительности (0)"),
    (255, "#8a8a8a", "нет данных: облака, тени, вода (255)"),
)
SEASONS = (("SPRING", "Весна"), ("SUMMER", "Лето"))


def read_scene(path: Path) -> dict:
    scene = json.loads(path.read_text(encoding="utf-8"))
    scene["rgb_path"] = path.parent / scene["rgb"]
    return scene


def mask_tags(path: Path) -> dict:
    dataset = gdal.Open(str(path))
    if dataset is None:
        raise QgsProcessingException(f"{path}: mask cannot be opened")
    return dataset.GetMetadata()


def mask_layer(path: Path, name: str) -> QgsRasterLayer:
    layer = QgsRasterLayer(str(path), name, "gdal")
    if not layer.isValid():
        raise QgsProcessingException(f"{path}: mask cannot be loaded")
    provider = layer.dataProvider()
    # NoData 255 is drawn as its own class so gaps differ from background on the map.
    provider.setUseSourceNoDataValue(1, False)
    classes = [
        QgsPalettedRasterRenderer.Class(value, QColor(color), label)
        for value, color, label in MASK_CLASSES
    ]
    layer.setRenderer(QgsPalettedRasterRenderer(provider, 1, classes))
    return layer


def parks_layer(path: Path) -> QgsVectorLayer:
    layer = QgsVectorLayer(f"{path}|layername=parks", "Границы парков", "ogr")
    if not layer.isValid():
        raise QgsProcessingException(f"{path}: layer 'parks' cannot be loaded")
    symbol = QgsFillSymbol.createSimple(
        {"style": "no", "outline_color": "#c2185b", "outline_width": "0.5"}
    )
    layer.renderer().setSymbol(symbol)
    text = QgsTextFormat()
    text.setFont(QFont("Arial"))
    text.setSize(7)
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(0.8)
    text.setBuffer(buffer)
    labels = QgsPalLayerSettings()
    labels.fieldName = "park_name"
    labels.setFormat(text)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(labels))
    layer.setLabelsEnabled(True)
    return layer


def add_label(layout, text, x, y, width, height, size, bold=False):
    label = QgsLayoutItemLabel(layout)
    label.setText(text)
    font = QFont("Arial")
    font.setPointSizeF(size)
    font.setBold(bold)
    label_format = QgsTextFormat()
    label_format.setFont(font)
    label_format.setSize(size)
    label.setTextFormat(label_format)
    layout.addLayoutItem(label)
    label.attemptMove(QgsLayoutPoint(x, y))
    label.attemptResize(QgsLayoutSize(width, height))
    return label


class BuildParksProject(QgsProcessingAlgorithm):
    def name(self):
        return "build_parks_project"

    def displayName(self):
        return "Проект QGIS: парки, RGB и маски за две даты"

    def createInstance(self):
        return BuildParksProject()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFile("PARKS", "parks.gpkg"))
        for key, title in SEASONS:
            self.addParameter(
                QgsProcessingParameterFile(f"{key}_SCENE", f"{title}: scene.json")
            )
            self.addParameter(
                QgsProcessingParameterFile(
                    f"{key}_MASK", f"{title}: маска растительности"
                )
            )
        self.addParameter(
            QgsProcessingParameterFileDestination("OUTPUT", "Проект", "QGIS (*.qgz)")
        )

    def processAlgorithm(self, parameters, context, feedback):
        output = Path(
            self.parameterAsFileOutput(parameters, "OUTPUT", context)
        ).resolve()
        project = QgsProject()
        project.setFilePathStorage(Qgis.FilePathType.Relative)
        project.setTitle("DPO_SPUTNIK: растительность в парках NYC")

        parks = parks_layer(
            Path(self.parameterAsFile(parameters, "PARKS", context)).resolve()
        )
        project.setCrs(parks.crs())
        project.addMapLayer(parks, False)
        root = project.layerTreeRoot()
        root.addLayer(parks)

        seasons = []
        for key, title in SEASONS:
            scene_path = Path(self.parameterAsFile(parameters, f"{key}_SCENE", context))
            scene = read_scene(scene_path.resolve())
            mask_path = Path(
                self.parameterAsFile(parameters, f"{key}_MASK", context)
            ).resolve()
            tags = mask_tags(mask_path)
            if (tags.get("scene_id"), tags.get("acquisition_date")) != (
                scene["scene_id"],
                scene["date"],
            ):
                raise QgsProcessingException(
                    f"{mask_path}: tags {tags.get('scene_id')} {tags.get('acquisition_date')} "
                    f"do not match {scene_path}"
                )
            mask = mask_layer(mask_path, f"Маска {scene['date']}")
            rgb = QgsRasterLayer(str(scene["rgb_path"]), f"RGB {scene['date']}", "gdal")
            if not rgb.isValid():
                raise QgsProcessingException(
                    f"{scene['rgb_path']}: RGB cannot be loaded"
                )
            if mask.crs() != parks.crs() or rgb.crs() != parks.crs():
                raise QgsProcessingException(
                    f"{title}: CRS of mask or RGB differs from parks"
                )
            group = root.addGroup(f"{title}, {scene['date']}")
            for layer in (mask, rgb):
                project.addMapLayer(layer, False)
                group.addLayer(layer)
            rgb_node = group.findLayer(rgb.id())
            rgb_node.setItemVisibilityChecked(False)
            if key == "SPRING":
                group.setItemVisibilityChecked(False)
            for theme, layer in ((f"{title}: маска", mask), (f"{title}: RGB", rgb)):
                record = QgsMapThemeCollection.MapThemeRecord()
                for visible in (parks, layer):
                    record.addLayerRecord(
                        QgsMapThemeCollection.MapThemeLayerRecord(visible)
                    )
                project.mapThemeCollection().insert(theme, record)
            seasons.append(
                {
                    "title": title,
                    "scene": scene,
                    "mask": mask,
                    "threshold": tags.get("ndvi_threshold", ""),
                }
            )

        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName(LAYOUT)
        layout.pageCollection().page(0).setPageSize(
            "A4", QgsLayoutItemPage.Orientation.Landscape
        )
        add_label(
            layout,
            "Растительность в парках Нью-Йорка: весна и лето 2022",
            10,
            6,
            277,
            10,
            15,
            bold=True,
        )
        maps = []
        for index, season in enumerate(seasons):
            x = 10 + index * 70
            item = QgsLayoutItemMap(layout)
            layout.addLayoutItem(item)
            item.attemptMove(QgsLayoutPoint(x, 26))
            item.attemptResize(QgsLayoutSize(66, 170))
            item.setCrs(parks.crs())
            item.zoomToExtent(season["mask"].extent())
            item.setFollowVisibilityPreset(True)
            item.setFollowVisibilityPresetName(f"{season['title']}: маска")
            item.setFrameEnabled(True)
            add_label(
                layout,
                f"{season['title']}: {season['scene']['date']}",
                x,
                19,
                66,
                6,
                10,
                bold=True,
            )
            maps.append(item)

        scale = QgsLayoutItemScaleBar(layout)
        scale.setStyle("Single Box")
        scale.setLinkedMap(maps[-1])
        scale.applyDefaultSize()
        scale.setUnits(Qgis.DistanceUnit.Kilometers)
        scale.setUnitLabel("км")
        scale.setNumberOfSegmentsLeft(0)
        scale.setNumberOfSegments(2)
        scale.setUnitsPerSegment(2)
        layout.addLayoutItem(scale)
        scale.attemptMove(QgsLayoutPoint(155, 180))

        legend = QgsLayoutItemLegend(layout)
        legend.setTitle("Маска растительности")
        legend.setLinkedMap(maps[-1])
        legend.setAutoUpdateModel(False)
        legend_root = legend.model().rootGroup()
        legend_root.removeAllChildren()
        mask_node = legend_root.addLayer(seasons[-1]["mask"])
        QgsLegendRenderer.setNodeLegendStyle(mask_node, QgsLegendStyle.Hidden)
        # Keep the three mask classes and drop the band caption the raster legend starts with.
        QgsMapLayerLegendUtils.setLegendNodeOrder(mask_node, [1, 2, 3])
        legend.model().refreshLayerLegend(mask_node)
        legend_root.addLayer(parks)
        layout.addLayoutItem(legend)
        legend.attemptMove(QgsLayoutPoint(155, 26))

        threshold = seasons[-1]["threshold"]
        lines = [
            f"{season['title']}: {season['scene']['date']}, {season['scene']['scene_id']}"
            for season in seasons
        ]
        lines += [
            "",
            "Contains modified Copernicus Sentinel data 2022:",
            "Sentinel-2 L2A, сетка 10 м, EPSG:32618 (WGS 84 / UTM 18N).",
            f"Маска: NDVI ≥ {threshold} на пригодных пикселях SCL (классы 4–6).",
            "Границы парков: NYC Parks Properties (NYC Open Data).",
            "Площади и доли: park_vegetation.csv, season_comparison.csv.",
        ]
        add_label(layout, "\n".join(lines), 155, 80, 132, 60, 7.5)
        project.layoutManager().addLayout(layout)
        # Open the project zoomed to the scene grid instead of an empty canvas.
        project.viewSettings().setDefaultViewExtent(
            QgsReferencedRectangle(seasons[-1]["mask"].extent(), parks.crs())
        )

        output.parent.mkdir(parents=True, exist_ok=True)
        if not project.write(str(output)):
            raise QgsProcessingException(f"{output}: project cannot be written")
        feedback.pushInfo(f"Проект сохранён с относительными путями: {output}")
        return {"OUTPUT": str(output), "LAYOUT": LAYOUT}
