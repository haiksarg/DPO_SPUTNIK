# Площади и сравнение двух дат по паркам

Стадия статистики читает две маски растительности и `parks.gpkg` и записывает `park_vegetation.csv` и `season_comparison.csv` по [контракту данных](data-contract.md). Для Нью-Йорка это весна (2022-03-18) и лето (2022-07-19) в EPSG:32618.

В общем запуске стадия вызывается как `dpo_sputnik.park_statistics.run(context)`: маски берутся из прогона, а `parks`, `epsg`, `periods` и `min_coverage_pct` — из конфигурации проекта.

```bash
dpo-sputnik run --config configs/nyc-2022.json --run-dir runs/nyc-2022
```

Отдельно, по готовым маскам:

```bash
python -m dpo_sputnik.park_statistics \
  --parks runs/nyc-inputs/NYC-Data/data/parks.gpkg \
  --first-mask runs/nyc-2022/results/vegetation_spring.tif \
  --last-mask runs/nyc-2022/results/vegetation_summer.tif \
  --epsg 32618 --periods spring summer \
  --min-coverage-pct 90 \
  --output-dir runs/nyc-statistics
```

## Как считается

- Для каждой ячейки 10 м, которую задевает парк, берётся площадь её пересечения с полигоном парка. Граничная ячейка, наполовину лежащая в парке, даёт половину своей площади. Дыры и MultiPolygon учитываются.
- `park_area_ha` — площадь полигона. `valid_area_ha` — сумма площадей ячеек с кодами `0` и `1`, `vegetation_area_ha` — с кодом `1`. NoData `255` в пригодную площадь не входит.
- `vegetation_pct` = растительность / пригодная площадь × 100, `coverage_pct` = пригодная площадь / площадь парка × 100. При нулевом знаменателе поле пустое.
- В `season_comparison.csv` обе доли считаются только по ячейкам, пригодным в обе даты. Имена колонок берутся из `periods` (для NYC — `spring_*` и `summer_*`). `common_valid_area_ha` — площадь общих ячеек, `change_pp` — доля второй даты минус доля первой в процентных пунктах.
- `quality_flag`: `ok` — покрытие не ниже `min_coverage_pct`, `low_coverage` — ниже, `no_coverage` — пригодных ячеек нет. В сезонной таблице флаг считается по общему покрытию.
- Площади округляются до 0,0001 га (1 м²), проценты — до 0,01. Разница в п. п. считается до округления долей.

`scene_id` и дата строки берутся из тегов `scene_id` и `acquisition_date` маски.

## Карта

`run(context)` после таблиц пишет в `results/`:

- `parks.qgz` — проект QGIS из пяти слоёв: границы парков, а для каждой даты — маска и RGB. Копии границ и RGB лежат в `results/map_data/`, все пути относительные, поэтому папку `results/` можно переносить целиком. NoData `255` рисуется отдельным классом. Проверено в QGIS 3.44.16: все пять слоёв загружаются, CRS проекта EPSG:32618, перенесённая копия открывается. При открытии карта может остаться на прежнем экстенте — тогда «Полный охват» (`Ctrl+Shift+F`).
- `map.png` — лист сравнения двух дат по четырём паркам: маски, доли растительности, легенда трёх состояний маски, масштаб, даты, `scene_id` и источники.

Макет A4 в самом QGIS собирает отдельный скрипт обработки `maps/build_parks_project.py`, PNG выгружается из макета:

```bash
QP=/Applications/QGIS.app/Contents/MacOS/qgis_process
D=runs/nyc-inputs/NYC-Data/data
R=runs/nyc-2022/results
$QP run maps/build_parks_project.py -- \
  PARKS=$D/parks.gpkg \
  SPRING_SCENE=$D/scenes/2022-03-18/scene.json \
  SUMMER_SCENE=$D/scenes/2022-07-19/scene.json \
  SPRING_MASK=$R/vegetation_spring.tif \
  SUMMER_MASK=$R/vegetation_summer.tif \
  OUTPUT=runs/nyc-layout/parks.qgz
$QP run native:printlayouttoimage --PROJECT_PATH=runs/nyc-layout/parks.qgz -- \
  LAYOUT="Парки NYC" DPI=150 GEOREFERENCE=false INCLUDE_METADATA=false OUTPUT=runs/nyc-layout/map.png
```

На Linux и Windows `qgis_process` лежит в каталоге `bin` установки QGIS. Скрипт останавливается, если теги маски не совпадают со `scene.json` или CRS маски и RGB отличается от CRS парков. QGIS 3.44 для macOS при экспорте пишет `ERROR 6: The PNG driver does not support update access to existing datasets`; PNG при этом записан полностью (`Successfully exported layout`).

## Сверка строки по маске

Независимая проверка — зональная гистограмма QGIS по центрам ячеек:

```bash
$QP run native:zonalhistogram -- INPUT_RASTER=$R/vegetation_summer.tif RASTER_BAND=1 \
  "INPUT_VECTOR=$D/parks.gpkg|layername=parks" COLUMN_PREFIX=px_ OUTPUT=runs/nyc-layout/zonal_summer.csv
```

Число пикселей класса × 100 м² отличается от площади в `park_vegetation.csv` только на граничных ячейках: гистограмма учитывает ячейку целиком по её центру, а стадия — точную площадь пересечения. Для Central Park 19.07.2022: 25 434 пикселя растительности (254,34 га, 78,89 %) против 254,3154 га и 78,88 % в таблице.

## Остановка на ошибке контракта

Стадия останавливается с сообщением `statistics stage stopped: …`, таблицы при этом не записываются и не заменяются. Проверяются:

- маска: один канал `uint8`, NoData `255`, CRS из конфигурации (для NYC — EPSG:32618), сетка без поворота, только коды `0`, `1`, `255`, теги `scene_id` и `acquisition_date` в формате ISO;
- две маски на одной сетке (размер, преобразование, CRS), первая дата раньше второй;
- `parks.gpkg`: слой `parks` типа Polygon или MultiPolygon в том же CRS, непустые уникальные `park_id`, непустые `park_name`, валидная геометрия;
- парк целиком лежит на сетке маски: сумма площадей пересечений совпадает с площадью полигона.

## Контрольный пример

Тесты в `tests/test_park_statistics.py` создают сетку 5 × 4 ячейки по 10 м, две маски и GeoPackage с двумя парками в конфигурации по умолчанию. Ожидаемые площади посчитаны вручную и записаны в начале файла теста.

```bash
python -m pytest -q tests/test_park_statistics.py
```
