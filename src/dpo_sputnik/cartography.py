from shutil import copyfile
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import rasterio
from PIL import Image, ImageDraw, ImageFont
from rasterio.features import geometry_mask, geometry_window


def _extent(parent, bounds):
    element = ET.SubElement(parent, "extent")
    for key, value in zip(("xmin", "ymin", "xmax", "ymax"), bounds, strict=True):
        ET.SubElement(element, key).text = str(value)


def _crs(parent, tag, crs):
    root = ET.SubElement(parent, tag)
    node = ET.SubElement(root, "spatialrefsys", {"nativeFormat": "Wkt"})
    ET.SubElement(node, "wkt").text = crs.to_wkt()
    ET.SubElement(node, "authid").text = crs.to_string()


def _project_qgz(output, scenes, paths, colors):
    with rasterio.open(output / paths[1][1]) as dataset:
        crs, bounds = dataset.crs, dataset.bounds
    title = "DPO_SPUTNIK — park vegetation"
    qgs = ET.Element("qgis", {"version": "3.40.0-Bratislava", "projectname": title})
    ET.SubElement(qgs, "title").text = title
    _crs(qgs, "projectCrs", crs)
    canvas = ET.SubElement(qgs, "mapcanvas", {"name": "theMapCanvas"})
    _extent(canvas, bounds)
    _crs(canvas, "destinationsrs", crs)
    tree = ET.SubElement(
        qgs, "layer-tree-group", {"checked": "Qt::Checked", "name": "", "expanded": "1"}
    )
    project_layers = ET.SubElement(qgs, "projectlayers")
    properties = ET.SubElement(qgs, "properties")
    spatial = ET.SubElement(properties, "SpatialRefSys")
    ET.SubElement(spatial, "ProjectionsEnabled", {"type": "int"}).text = "1"
    path_settings = ET.SubElement(properties, "Paths")
    ET.SubElement(path_settings, "Absolute", {"type": "bool"}).text = "false"

    def layer(parent, source, key, name, checked, raster=True):
        # QGIS replaces layer ids of 10 characters or fewer with new ones,
        # which leaves the layer tree pointing at layers that do not exist.
        key = f"dpo_sputnik_{key}"
        provider = "gdal" if raster else "ogr"
        ET.SubElement(
            parent,
            "layer-tree-layer",
            {
                "id": key,
                "name": name,
                "source": source,
                "providerKey": provider,
                "checked": "Qt::Checked" if checked else "Qt::Unchecked",
                "expanded": "1",
            },
        )
        item = ET.SubElement(
            project_layers, "maplayer", {"type": "raster" if raster else "vector"}
        )
        for tag, value in (
            ("id", key),
            ("datasource", source),
            ("layername", name),
            ("provider", provider),
        ):
            ET.SubElement(item, tag).text = value
        _extent(item, bounds)
        _crs(item, "srs", crs)
        return item

    parks = layer(
        tree,
        "./map_data/parks.gpkg|layername=parks",
        "parks",
        "Park boundaries",
        True,
        raster=False,
    )
    parks.set("geometry", "Polygon")
    renderer = ET.SubElement(
        parks, "renderer-v2", {"type": "singleSymbol", "symbollevels": "0"}
    )
    symbols = ET.SubElement(renderer, "symbols")
    symbol = ET.SubElement(
        symbols, "symbol", {"name": "0", "type": "fill", "alpha": "1"}
    )
    fill = ET.SubElement(
        symbol, "layer", {"class": "SimpleFill", "enabled": "1", "pass": "0"}
    )
    options = ET.SubElement(fill, "Option", {"type": "Map"})
    for key, value in (
        ("style", "no"),
        ("outline_style", "solid"),
        ("outline_color", "255,205,60,255"),
        ("outline_width", "0.5"),
    ):
        ET.SubElement(
            options, "Option", {"type": "QString", "name": key, "value": value}
        )
    for index in (1, 0):
        scene, (mask, rgb) = scenes[index], paths[index]
        date = scene.date.isoformat()
        group = ET.SubElement(
            tree,
            "layer-tree-group",
            {
                "name": date,
                "expanded": "1",
                "checked": "Qt::Checked" if index == 1 else "Qt::Unchecked",
            },
        )
        mask_layer = layer(
            group, f"./{mask}", f"mask_{index}", "Vegetation mask", index == 1
        )
        pipe = ET.SubElement(mask_layer, "pipe")
        rendered = ET.SubElement(
            pipe,
            "rasterrenderer",
            {
                "type": "paletted",
                "band": "1",
                "opacity": "0.72",
                "alphaBand": "-1",
            },
        )
        palette = ET.SubElement(rendered, "colorPalette")
        for value, label, color, alpha in (
            (0, "Observed background", colors[0], "0"),
            (1, "Vegetation", colors[1], "255"),
            (255, "NoData", colors[2], "255"),
        ):
            ET.SubElement(
                palette,
                "paletteEntry",
                {
                    "value": str(value),
                    "label": label,
                    "color": color,
                    "alpha": alpha,
                },
            )
        rgb_layer = layer(
            group, f"./{rgb}", f"rgb_{index}", "Sentinel-2 RGB", index == 1
        )
        ET.SubElement(
            ET.SubElement(rgb_layer, "pipe"),
            "rasterrenderer",
            {
                "type": "multibandcolor",
                "opacity": "1",
                "alphaBand": "-1",
                "redBand": "1",
                "greenBand": "2",
                "blueBand": "3",
            },
        )
    with ZipFile(output / "parks.qgz", "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(
            "parks.qgs", ET.tostring(qgs, encoding="utf-8", xml_declaration=True)
        )


def render_maps(context, parks, rows):
    """Make a portable QGIS project and a two-date comparison sheet."""
    assets = context.output / "map_data"
    assets.mkdir()
    copyfile(context.config.parks, assets / "parks.gpkg")
    paths = []
    for mask, scene, period in zip(
        context.masks, context.scenes, context.config.periods, strict=True
    ):
        rgb = f"map_data/rgb_{period}.tif"
        copyfile(scene.rgb, context.output / rgb)
        paths.append((mask.name, rgb))
    colors = ("#b2b7ae", "#29bf72", "#b687d5")
    _project_qgz(context.output, context.scenes, paths, colors)

    title_font = ImageFont.load_default(size=32)
    body_font = ImageFont.load_default(size=20)
    small_font = ImageFont.load_default(size=15)
    cell_width, cell_height = 470, 235
    image = Image.new("RGB", (1100, 4 * cell_height + 225), "#17232a")
    draw = ImageDraw.Draw(image)
    draw.text((40, 24), "NYC parks · Vegetation masks", font=title_font, fill="white")
    draw.text(
        (40, 70),
        f"Sentinel-2 L2A · NDVI >= {context.config.threshold:.2f} · 10 m",
        font=body_font,
        fill="#c6d6db",
    )
    labels = {(row["park_id"], row["date"]): row["vegetation_pct"] for row in rows}

    for index, (scene, mask) in enumerate(
        zip(context.scenes, context.masks, strict=True)
    ):
        base_x = 40 + index * 520
        date = scene.date.isoformat()
        draw.text((base_x, 107), date, font=body_font, fill="white")
        with rasterio.open(scene.rgb) as rgb, rasterio.open(mask) as raster:
            for row, park in enumerate(parks):
                y = 148 + row * cell_height
                draw.text(
                    (base_x, y),
                    f"{park.park_name}  ·  {labels[park.park_id, date]}%",
                    font=body_font,
                    fill="white",
                )
                window = geometry_window(raster, [park.geometry], pad_x=8, pad_y=8)
                transform = raster.window_transform(window)
                values = raster.read(1, window=window)
                background = np.moveaxis(rgb.read((1, 2, 3), window=window), 0, -1)
                if background.dtype != np.uint8:
                    ceiling = max(1.0, float(np.nanpercentile(background, 98)))
                    background = np.clip(background / ceiling * 255, 0, 255).astype(
                        "uint8"
                    )
                inside = geometry_mask(
                    [park.geometry],
                    out_shape=values.shape,
                    transform=transform,
                    invert=True,
                )
                for code, color in ((1, (41, 191, 114)), (255, (182, 135, 213))):
                    where = inside & (values == code)
                    background[where] = 0.40 * background[where] + 0.60 * np.asarray(
                        color
                    )
                boundary = geometry_mask(
                    [park.geometry.boundary],
                    out_shape=values.shape,
                    transform=transform,
                    invert=True,
                    all_touched=True,
                )
                background[boundary] = (255, 205, 60)
                panel = Image.fromarray(background)
                scale = min(cell_width / panel.width, (cell_height - 42) / panel.height)
                panel = panel.resize(
                    (round(panel.width * scale), round(panel.height * scale)),
                    Image.Resampling.NEAREST,
                )
                image.paste(panel, (base_x, y + 29))
                bar_len = round(100 / abs(transform.a) * scale)
                bar_y = y + 18 + panel.height
                draw.rectangle(
                    (base_x + 7, bar_y - 4, base_x + 10 + bar_len, bar_y + 18),
                    fill="#17232a",
                )
                draw.line(
                    (base_x + 9, bar_y + 2, base_x + 9 + bar_len, bar_y + 2),
                    fill="white",
                    width=2,
                )
                draw.text(
                    (base_x + 9, bar_y + 4), "100 m", font=small_font, fill="white"
                )
    y = image.height - 70
    for x, color, label in (
        (40, colors[1], "Vegetation"),
        (255, colors[0], "Background (RGB)"),
        (500, colors[2], "NoData"),
        (690, "#ffcd3c", "Park boundary"),
    ):
        draw.rectangle((x, y + 4, x + 17, y + 19), fill=color)
        draw.text((x + 25, y), label, font=small_font, fill="white")
    draw.text(
        (40, y + 31),
        "Sources: Copernicus Sentinel-2 and NYC Parks Properties. Percentages use observed area.",
        font=small_font,
        fill="#c6d6db",
    )
    image.save(context.output / "map.png")
