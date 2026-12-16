# Публичный набор NYC Inputs v1

Набор содержит входы полного расчёта для четырёх парков Нью-Йорка. Растры и метки побайтно совпадают с входами проверенного релиза [v1.0](https://github.com/haiksarg/DPO_SPUTNIK/releases/tag/v1.0). Архив включает два манифеста сцен, каналы красного и ближнего ИК диапазона, слои пригодности, RGB, границы парков и контрольные метки `reference.gpkg`.

- **Contains modified Copernicus Sentinel data (2022).** Сцены Sentinel‑2 L2A, тайл T18TWL от 18.03.2022 и 19.07.2022. Команда вырезала область интереса, пересчитала каналы в отражательную способность и привела слои к сетке 10 м. [Условия использования Copernicus Sentinel](https://ewds.climate.copernicus.eu/licences/ec-sentinel)
- **NYC Department of Parks and Recreation, NYC Parks Properties.** Четыре отобранных полигона преобразованы в EPSG:32618. [Набор границ](https://data.cityofnewyork.us/Recreation/Parks-Properties/enfh-gkve) · [Условия NYC Open Data](https://cityofnewyork.github.io/opendatatsm/publicpolicies.html)
- **Контрольная разметка команды DPO_SPUTNIK.** Метки сделаны по мартовской аэрофотосъёмке NYC Office of Technology and Innovation и июльской USDA NAIP. В архив входят итоговые метки. [NYC OTI](https://tiles.arcgis.com/tiles/yG5s3afENB5iO9fj/arcgis/rest/services/NYC_Orthos_2022/MapServer) · [USDA NAIP](https://naip-usdaonline.hub.arcgis.com/)

[Подробное происхождение данных](https://github.com/haiksarg/DPO_SPUTNIK/blob/v1.0/docs/data-provenance.md)
