# Data quality report

Last updated: 2026-12-09. All 71 downloaded files opened correctly. None is an HTML error page, none is empty, and there are no duplicate files (checked by SHA-256). The problems below are about content, not broken files.

## Checks run on every file

| Check | Result |
| --- | --- |
| Download completed (HTTP 200, size > 0) | 71 of 71 kept files. 2 attempts failed and were logged, and nothing was saved for them |
| HTML error page disguised as data | 0 found |
| File opens (CSV parsed, ZIP tested, TIFF header read, PDF ends with `%%EOF`) | 71 of 71 |
| Duplicate files (same SHA-256) | 0 |
| API keys written in logs | 0 (redacted automatically) |

## Content problems found

1. **The official basin polygon is larger than the commonly quoted catchment.** The WRA polygon for 鹽水溪 (basin 1650) covers 404.5 km² and includes the Annan drainage plain (鹽水溪排水, 安順寮排水). Many reports quote about 222 km² for the natural river catchment (this figure is from memory and needs checking). State which definition you use.
2. **The name trap: 鹽水區 is not in the Yanshui basin.** 鹽水區 (Yanshui District) lies on the 急水溪 / 八掌溪 side. Never select data by the word 鹽水 alone; use basin code 1650 or the polygon.
3. **Only one long-term discharge station.** 新市 (1650H006) is the only discharge station inside the basin. It measures 146.46 km² of upstream area, not the urban lower basin.
4. **2011 discharge table not found by text search** in the 2011 yearbook (level and sediment tables were found). It may be a scanned image page. Check by eye before extraction.
5. **Yearbook values are in PDF tables.** The text comes out in a jumbled order (verified on the 2020 volume, page 421). Extraction must be checked against the printed page.
6. **Two stations have wrong coordinates in the WRA list.** `1140H052 中正橋(即時)` (新店溪, Taipei) and `1590H021 地頭港橋` (急水溪) fall inside the Yanshui polygon. Their coordinates are wrong in the source; exclude them.
7. **Many Yanshui water level stations are closed (已廢)** or opened recently (2017–2023). Only 新市 has a record back to 1991.
8. **Rainfall and temperature are interpolated grids** (5 km). They are good for long-term averages but smooth out local storms. 12 grid points lie inside the basin.
9. **Missing-value codes:** groundwater quality uses `-999999` (e.g. lead missing in 4,885 of 9,509 rows). These must become empty (NULL), never zero.
10. **Groundwater statistics use a different well code** (e.g. `00000001`) from the well list (`3132016GW…`). They cannot be joined to coordinates yet.
11. **Land-use survey classes changed** in 2015 (104年版) and 2019 (108年版). Compare only grouped classes (agriculture, built-up, water and so on) across editions.
12. **WorldCover 2020 and 2021 used different algorithms** (v100 vs v200). The producer warns that differences between them are not real change.
13. **GHSL built-up and population are modelled** from satellite images. They are consistent over time but not official counts.
14. **Copernicus DEM is a surface model** that includes buildings and trees; in the city it overstates ground height.
15. **Flood points are reports, not measurements.** 2024–2025 have many more points (238, 259) than 2022 (1). Part of that difference may come from changes in reporting.
16. **Practice data are separate.** The earlier files in `restoration of river project available data/` are northern-Taiwan water quality and one hour of weather. They are not used here.
