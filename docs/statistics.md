# Площади и сравнение весны и лета по паркам

Стадия статистики читает две маски растительности и `parks.gpkg` и записывает `park_vegetation.csv` и `season_comparison.csv` по [контракту данных](data-contract.md).

```bash
python -m dpo_sputnik.park_statistics \
  --parks NYC-Data/data/parks.gpkg \
  --spring-mask runs/nyc/vegetation_spring.tif \
  --summer-mask runs/nyc/vegetation_summer.tif \
  --min-coverage-pct 90 \
  --output-dir runs/nyc/statistics
```

В общем запуске та же стадия вызывается как `dpo_sputnik.park_statistics.run(context)`: маски берутся из прогона, `parks` и `min_coverage_pct` — из конфигурации проекта.

## Как считается

- Для каждой ячейки 10 м, которую задевает парк, берётся площадь её пересечения с полигоном парка. Граничная ячейка, наполовину лежащая в парке, даёт половину своей площади. Дыры и MultiPolygon учитываются.
- `park_area_ha` — площадь полигона. `valid_area_ha` — сумма площадей ячеек с кодами `0` и `1`, `vegetation_area_ha` — с кодом `1`. NoData `255` в пригодную площадь не входит.
- `vegetation_pct` = растительность / пригодная площадь × 100, `coverage_pct` = пригодная площадь / площадь парка × 100. При нулевом знаменателе поле пустое.
- В `season_comparison.csv` обе доли считаются только по ячейкам, пригодным в обе даты. `common_valid_area_ha` — их площадь, `change_pp` — летняя доля минус весенняя в процентных пунктах.
- `quality_flag`: `ok` — покрытие не ниже `--min-coverage-pct`, `low_coverage` — ниже, `no_coverage` — пригодных ячеек нет. В сезонной таблице флаг считается по общему покрытию.
- Площади округляются до 0,0001 га (1 м²), проценты — до 0,01. Разница в п. п. считается до округления долей.

`scene_id` и дата строки берутся из тегов `scene_id` и `acquisition_date` маски. В общем запуске они дополнительно сверяются со сценами конфигурации.

## Карта QGIS

Проект `parks.qgz` собирается скриптом обработки QGIS 3.44, а PNG выгружается из его макета:

```bash
QP=/Applications/QGIS.app/Contents/MacOS/qgis_process
$QP run maps/build_parks_project.py -- \
  PARKS=NYC-Data/data/parks.gpkg \
  SPRING_SCENE=NYC-Data/data/scenes/2022-03-18/scene.json \
  SUMMER_SCENE=NYC-Data/data/scenes/2022-07-19/scene.json \
  SPRING_MASK=runs/nyc/vegetation_spring.tif \
  SUMMER_MASK=runs/nyc/vegetation_summer.tif \
  OUTPUT=runs/nyc/parks.qgz
$QP run native:printlayouttoimage --PROJECT_PATH=runs/nyc/parks.qgz -- \
  LAYOUT="Парки NYC" DPI=150 GEOREFERENCE=false INCLUDE_METADATA=false OUTPUT=runs/nyc/map.png
```

На Linux и Windows `qgis_process` лежит в каталоге `bin` установки QGIS.

- Проект хранит относительные пути: маски рядом с проектом, границы и RGB — в `NYC-Data/data`. Каталоги `runs/` и `NYC-Data/` можно перенести вместе.
- Слои: границы парков, а для каждой даты — маска и RGB. NoData `255` рисуется отдельным серым классом, поэтому пропуски не сливаются с фоном. Темы карты: «Весна: маска», «Лето: маска», «Весна: RGB», «Лето: RGB».
- Макет «Парки NYC» (A4): две карты масок, легенда трёх состояний маски и границ парков, масштаб в км, даты и `scene_id`, порог NDVI из тегов маски и источники данных.
- Скрипт останавливается, если теги маски (`scene_id`, `acquisition_date`) не совпадают со `scene.json` или CRS маски и RGB отличается от CRS парков.
- QGIS 3.44 для macOS при экспорте пишет `ERROR 6: The PNG driver does not support update access to existing datasets`: после записи он пытается дописать в PNG сведения через GDAL. PNG при этом записан полностью (`Successfully exported layout`).

## Сверка строки по маске

Независимая проверка — зональная гистограмма QGIS по центрам ячеек:

```bash
$QP run native:zonalhistogram -- INPUT_RASTER=runs/nyc/vegetation_summer.tif RASTER_BAND=1 \
  "INPUT_VECTOR=NYC-Data/data/parks.gpkg|layername=parks" COLUMN_PREFIX=px_ OUTPUT=runs/nyc/zonal_summer.csv
```

Число пикселей класса × 100 м² отличается от площади в `park_vegetation.csv` только на граничных ячейках: гистограмма учитывает ячейку целиком по её центру, а стадия — точную площадь пересечения.

## Остановка на ошибке контракта

Стадия останавливается с кодом 2 и сообщением `statistics stage stopped: …`, таблицы при этом не записываются и не заменяются. Проверяются:

- маска: один канал `uint8`, NoData `255`, CRS WGS 84 / UTM (для NYC — EPSG:32618), сетка без поворота, только коды `0`, `1`, `255`, теги `scene_id` и `acquisition_date` в формате ISO;
- две маски на одной сетке (размер, преобразование, CRS), весенняя дата раньше летней;
- `parks.gpkg`: слой `parks` типа Polygon или MultiPolygon в той же зоне WGS 84 / UTM, что и маски, непустые уникальные `park_id`, непустые `park_name`, валидная геометрия;
- парк целиком лежит на сетке маски: сумма площадей пересечений совпадает с площадью полигона.

## Контрольный пример

Тесты в `tests/test_park_statistics.py` создают сетку 5 × 4 ячейки по 10 м, две маски и GeoPackage с двумя парками. Ожидаемые площади посчитаны вручную и записаны в начале файла теста.

```bash
python -m pytest -q tests/test_park_statistics.py
```
