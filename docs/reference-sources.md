# Источники снимков и границ для Нью-Йорка

Для релиза используем четыре официальных контура NYC Parks Properties. `parks.gpkg` содержит Central Park (M010), Prospect Park (B073), Marcus Garvey Park (M058) и Crotona Park (X010) в EPSG:32618. Входы и контрольные суммы команды опубликованы в PR №8. Готовые растры передаются в `NYC-Data.zip`. [NYC Parks Properties](https://data.cityofnewyork.us/Recreation/Parks-Properties/enfh-gkve) · [PR №8](https://github.com/haiksarg/DPO_SPUTNIK/pull/8)

## Sentinel‑2

| Сцена | ID продукта Sentinel‑2 L2A |
| --- | --- |
| 18.03.2022 | `S2A_MSIL2A_20220318T154001_N0510_R011_T18TWL_20240527T041049` |
| 19.07.2022 | `S2A_MSIL2A_20220719T154951_N0510_R054_T18TWL_20240705T002349` |

Обе сцены относятся к тайлу T18TWL. Каналы B04 и B08 сохранены как отражательная способность на общей сетке 10 м. Параметры каждого продукта зафиксированы в `MTD_MSIL2A.xml` и `source.json`. Для выбранных продуктов коэффициенты дают `(DN − 1000) / 10000`. Классы SCL 4, 5 и 6 считаются пригодными. SCL 20 м переносится на общую сетку ближайшим соседом. [Каталог Copernicus](https://stac.dataspace.copernicus.eu/v1/collections/sentinel-2-l2a)

Пригодное покрытие ниже рассчитано по SCL с учётом площади пересечения граничных ячеек. В архиве таблица `data/coverage.csv` дополнительно учитывает пригодность каналов отражательной способности.

| Парк | 18 марта | 19 июля | Общее покрытие |
| --- | ---: | ---: | ---: |
| Central Park | 99,65% | 94,97% | 94,62% |
| Prospect Park | 99,57% | 98,35% | 97,91% |
| Marcus Garvey Park | 100,00% | 100,00% | 100,00% |
| Crotona Park | 97,80% | 96,70% | 96,70% |

## Независимое ортофото

| Парк | NYC OTI · март 2022 | USDA NAIP · июль 2022 |
| --- | --- | --- |
| Central Park | 18.03 | 19.07 |
| Prospect Park | 16.03 или 30.03 | 19.07 |
| Marcus Garvey Park | 18.03 | 19.07 |
| Crotona Park | 16.03 | 19.07 |

Весенний источник — тайловый сервис NYC OTI `NYC_Orthos_2022`. Уровень кэша 18 даёт шаг около 0,45 м на местности в Нью-Йорке. Ортофото покрывает все четыре парка. Для Prospect Park использована мартовская мозаика, поэтому в эталоне записан интервал `2022-03-16/2022-03-30`. При оценке учитываем возможный разброс дат относительно Sentinel‑2. Для городского ортофото действует CC BY 4.0 с атрибуцией NYC OTI. [Сервис NYC OTI](https://tiles.arcgis.com/tiles/yG5s3afENB5iO9fj/arcgis/rest/services/NYC_Orthos_2022/MapServer) · [Условия использования](https://github.com/CityOfNewYork/nyc-geo-metadata/blob/main/Metadata/Metadata_AerialImagery.md)

Летний источник — плитки USDA NAIP `4007309_sw`, `4007309_ne` и `4007317_sw` от 19.07.2022, исходное разрешение 0,6 м. В комплекте оба орто приведены к EPSG:32618 и выходному пикселю 0,5 м. Даты, идентификаторы кадров и пути обрезок сохранены в `data/orthos-inventory.json`. [USDA NAIP](https://naip-usdaonline.hub.arcgis.com/)

Четыре полигона покрыты ортофото на обе даты. Правила отбора ячеек, разметки и повтор оценки приведены в [протоколе Нью-Йорка](reference-nyc.md).
