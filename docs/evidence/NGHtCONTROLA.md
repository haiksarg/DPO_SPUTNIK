# Карточка NGHtCONTROLA — Комлев Кирилл

Задача [#3](https://github.com/haiksarg/DPO_SPUTNIK/issues/3) «Зональная статистика, таблицы и карта QGIS», ветка `feat/park-statistics`.

## Шаг 1. Контрольные входы и ожидаемый расчёт

- **Дата, issue / PR и коммит:** 14.12.2026, #3, коммит [`5c7a89e`](https://github.com/NGHtCONTROLA/DPO_SPUTNIK/commit/5c7a89eebdda817bd9a4d7846a8377dac0ff8ea2).
- **Что сделал и какой критерий закрыл:** стадия `dpo_sputnik.park_statistics`. Площадь граничной ячейки считается как площадь её пересечения с полигоном (`shapely`). Пишутся `park_vegetation.csv` и `season_comparison.csv`, сезонные доли считаются на общей пригодной площади. Сделаны тесты на известную площадь, NoData, нулевое покрытие, несовместимую геопривязку и ошибки контракта, которые останавливают стадию с диагностикой.
- **Входы:** искусственная сетка 5 × 4 ячейки по 10 м в EPSG:32637 (левый верхний угол 557000, 5234000), летняя и осенняя маски с кодами 0/1/255 и GeoPackage со слоем `parks`. Всё создаётся в `tests/test_park_statistics.py`.
- **Ожидаемый расчёт:**
  - парк A: 25 × 20 м = 0,0500 га, ячейки столбца 2 разрезаны границей и дают по 50 м² из 100;
  - лето: пригодно 400 м², растительность 250 м², то есть 62,50 % при покрытии 80,00 %; осень: 400 м² и 300 м², то есть 75,00 %;
  - общая пригодная площадь 300 м² (покрытие 60,00 %): лето 50,00 %, осень 66,67 %, изменение +16,67 п. п.;
  - парк B целиком в NoData: доли пустые, флаг `no_coverage`;
  - полигон с дырой 6 × 10 м: 600 − 60 = 540 м².
- **Как повторить:** `python -m pytest -q tests/test_park_statistics.py`; таблицы — `python -m dpo_sputnik.park_statistics --parks … --summer-mask … --autumn-mask … --min-coverage-pct 90 --output-dir …` (подробно в `docs/statistics.md`).
- **Что получилось:** `python -m pytest -q` — 24 passed (8 тестов маски и 16 статистики), Ruff без замечаний. Девять ошибок контракта завершают стадию с кодом 2 и сообщением `statistics stage stopped: …`, таблицы при этом не пишутся и прежние не перезаписываются.
- **Передано и ограничения:** формат `run(context)` совпадает с общим запуском Айка (`statistics_module`). Карту QGIS и `map.png` добавлю на шаге 2 на реальных входах Андрея. Добавлена зависимость `shapely>=2,<3`. На macOS 14 arm64 последней `rasterio` нет готового колеса, она ставится командой `python -m pip install --only-binary=rasterio "rasterio>=1.4,<2"`.

## Шаг 2. Таблицы, QGIS, PNG, тесты и ручная сверка

- **Дата, issue / PR и коммит:** 15.12.2026, #3, [PR #7](https://github.com/haiksarg/DPO_SPUTNIK/pull/7), коммиты [`6685a30`](https://github.com/NGHtCONTROLA/DPO_SPUTNIK/commit/6685a30) (переход на контракт NYC) и [`393b0d6`](https://github.com/NGHtCONTROLA/DPO_SPUTNIK/commit/393b0d684f0b098e5b579cc20d16ed7cb6ac2924) (карта QGIS и доказательства).
- **Что сделал и какой критерий закрыл:** перевёл стадию на контракт NYC из PR #9: весна и лето, `change_pp` — летняя доля минус весенняя, CRS — зона WGS 84 / UTM из данных (EPSG:32618), зона парков должна совпадать с зоной масок. Посчитал обе таблицы, собрал проект QGIS скриптом `maps/build_parks_project.py`, выгрузил PNG из макета и вручную сверил строку Central Park по маске.
- **Входы:** пакет NYC-Data — `parks.gpkg` (B073, M010, M058, X010) и сцены 2022-03-18 и 2022-07-19 из PR #8; все 328 файлов совпали с `SHA256.csv`. Маски — `dpo-sputnik mask --threshold 0.50`, порог покрытия 90 %.
- **Как повторить:** команды масок, таблиц, сборки проекта, экспорта PNG и сверки — в `docs/statistics.md`:
  - `python -m dpo_sputnik.park_statistics --parks NYC-Data/data/parks.gpkg --spring-mask runs/nyc/vegetation_spring.tif --summer-mask runs/nyc/vegetation_summer.tif --min-coverage-pct 90 --output-dir runs/nyc/statistics`
  - `qgis_process run maps/build_parks_project.py -- … OUTPUT=runs/nyc/parks.qgz`
  - `qgis_process run native:printlayouttoimage --PROJECT_PATH=runs/nyc/parks.qgz -- LAYOUT="Парки NYC" DPI=150 GEOREFERENCE=false INCLUDE_METADATA=false OUTPUT=runs/nyc/map.png`
- **Что получилось:**
  - [`park_vegetation.csv`](NGHtCONTROLA/park_vegetation.csv) — 8 строк, [`season_comparison.csv`](NGHtCONTROLA/season_comparison.csv) — 4 строки, все флаги `ok`.
  - Central Park, 2022-07-19: площадь 339,5211 га, пригодно 322,4093 га, растительность 254,3154 га — 78,88 %, покрытие 94,96 %. На общей пригодной площади 321,2093 га (94,61 %) весна 12,72 %, лето 78,83 %, изменение +66,10 п. п.
  - Ручная сверка строки — зональная гистограмма QGIS по центрам ячеек ([`zonal_summer.csv`](NGHtCONTROLA/zonal_summer.csv)): 25 434 пикселя растительности = 254,34 га против 254,3154 га, 32 240 пригодных = 322,40 га против 322,4093 га, доля 78,89 % против 78,88 %. Разница не больше трёх пикселей и вся из граничных ячеек: гистограмма берёт ячейку целиком по центру, стадия — точную площадь пересечения.
  - Площади парков и покрытие на обе даты и общее совпали до сотых с `qa-summary.json` из NYC-Data, где покрытие тоже считается по точному пересечению.
  - [`map.png`](NGHtCONTROLA/map.png): две карты масок с датами, легенда трёх состояний маски и границ парков, масштаб, `scene_id` обеих сцен, порог NDVI и источники. Проект открывается в QGIS 3.44 с пятью слоями без недоступных источников; все пути относительные.
  - `python -m pytest -q` — 25 passed (8 тестов маски и 17 статистики).
- **Передано и ограничения:** таблицы и строка Central Park переданы Мурату для сверки с маской. Колонки следуют контракту из PR #9; пока он не влит, `docs/data-contract.md` в `main` описывает прежний вариант. `run(context)` пока пишет только таблицы: `parks.qgz` и `map.png` строятся отдельной командой, потому что требуют QGIS. QGIS 3.44 для macOS при экспорте PNG печатает `ERROR 6` о дозаписи в PNG — файл при этом записан полностью.

## Шаг 3. Приёмка: повтор из чистой копии, QGIS и проверка входов

- **Дата, issue / PR и коммит:** 15.12.2026, #3 и [#12](https://github.com/haiksarg/DPO_SPUTNIK/issues/12), [PR #7](https://github.com/haiksarg/DPO_SPUTNIK/pull/7): в ветку влита интеграционная ветка [PR #10](https://github.com/haiksarg/DPO_SPUTNIK/pull/10) (`c541355`), исправление проекта QGIS — коммит [`ade60ef`](https://github.com/NGHtCONTROLA/DPO_SPUTNIK/commit/ade60ef827ad649bb0849338be27a52283d17381). Проверка входов Андрея — ревью [PR #8](https://github.com/haiksarg/DPO_SPUTNIK/pull/8).
- **Что сделал и какой критерий закрыл:** повторил маски и таблицы из чистой копии PR #10, открыл `parks.qgz` в QGIS Desktop, проверил пять слоёв и повторно открыл карту после переноса папки (#12). Нашёл и исправил ошибку, из-за которой проект открывался без слоёв. Проверил входы из PR #8 по манифесту и своему расчёту. Обновил `docs/statistics.md` под общий запуск NYC.
- **Входы, версии и параметры:** NYC-Data (328 из 328 SHA-256 совпали с `SHA256.csv`), сцены `S2A_MSIL2A_20220318T154001_N0510_R011_T18TWL_20240527T041049` и `S2A_MSIL2A_20220719T154951_N0510_R054_T18TWL_20240705T002349`, EPSG:32618, порог NDVI 0,50, покрытие 90 %, `configs/nyc-2022.json`. Python 3.12, rasterio 1.5.2 (GDAL 3.12.2), QGIS 3.44.16-Solothurn (ревизия 2a547277) на macOS.
- **Как повторить:** стадии `mask` и `statistics` — те же функции, что вызывает `dpo-sputnik run --config configs/nyc-2022.json` (`write_mask` и `dpo_sputnik.park_statistics.run`); стадию оценки по эталону не запускал, для неё нужен пакет `NYC-Evaluation`. Затем открыть `results/parks.qgz` в QGIS, скопировать папку `results/` в другое место и открыть копию.
- **Что получилось:**
  - маски попиксельно совпали с масками шага 2, `park_vegetation.csv` и `season_comparison.csv` совпали с таблицами шага 2 побайтно;
  - `parks.qgz` из PR #10 в QGIS 3.44.16 открывался с пустой картой: дерево слоёв есть, а слоёв нет, CRS проекта не задан ([скриншот](NGHtCONTROLA/qgis-pr10-before.jpg)). QGIS заменяет идентификаторы слоёв длиной до 10 символов (`parks`, `mask_1`, …), и дерево ссылается на несуществующие слои; без `SpatialRefSys/ProjectionsEnabled` он не читает CRS проекта;
  - после исправления `cartography.py` загружаются все пять слоёв — границы парков, маска и RGB за 2022-07-19 и за 2022-03-18, CRS EPSG:32618 ([скриншот](NGHtCONTROLA/qgis-pr10-fixed.jpg)); копия в другой папке открывается, растры читаются из нового места ([скриншот](NGHtCONTROLA/qgis-pr10-moved.jpg)); таблицы после исправления не изменились;
  - `python -m pytest -q` — 28 passed без трёх модулей проверки по эталону (им нужен `fiona`), Ruff без замечаний.
- **Проверка входов Андрея (PR #8):** `parks.gpkg`, `scene.json`, `source.json`, `MTD_MSIL2A.xml` и манифесты совпадают с `SHA256.csv`; площади парков и покрытие из `coverage.csv` совпадают с моим расчётом (Central Park 339,5211 га, общее покрытие 94,61 %). Замечания: `coverage.csv` сохранён с LF вместо CRLF и не совпадает со своей суммой в манифесте; в PR нет `verify_nyc.py` и растров сцен; путь входов в `data/` расходится с `runs/nyc-inputs/` из конфигурации.
- **Передано и ограничения:** исправление `cartography.py` и обновлённый `docs/statistics.md` — в PR #7. Проект открывается на прежнем экстенте холста, карту показывает «Полный охват». Полный `dpo-sputnik run` со стадией оценки остаётся за общим прогоном.
