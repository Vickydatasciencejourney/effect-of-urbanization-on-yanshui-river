# Data dictionary: Yanshui River research data

Last updated: 2026-12-09. Every file listed here is an original download in `raw/`. Nothing in `raw/` has been edited.

Coordinate systems used by the sources:

- **EPSG:3826 (TWD97 TM2, metres)**: WRA shapefiles and station lists (`x`, `y`, `locationbytwd97`).
- **TWD97 longitude/latitude (≈ WGS84)**: township boundaries, TCCIP grids.
- **EPSG:54009 (Mollweide)**: GHSL rasters.
- **EPSG:4326**: WorldCover and Copernicus DEM.

## Watershed and GIS (`raw/watershed_gis/`)

| File | Key fields | Meaning |
| --- | --- | --- |
| `WRA_BASIN_shp.zip` → `basin/basin.*` | `BASIN_NO`, `BASIN_NAME`, `AREA` (m²), `EXTENT` | One polygon per river basin. Yanshui = `BASIN_NO 1650`, area 404,456,036 m² |
| `WRA_SUBBASIN_shp.zip` | `RV_NO`, `RV_NAME`, `BASIN_NO` | Sub-catchments; 鹽水溪 = `165000130` |
| `WRA_RIVER_shp.zip` | `NAME`, `ALIAS` | River centre lines (text in CP950/Big5) |
| `WRA_RIVERPOLY_shp.zip` | river name fields | River channel polygons |
| `NLSC_township_boundaries_TWD97_1140318.zip` → `TOWN_MOI_1140318.*` | `COUNTYNAME`, `TOWNNAME`, `TOWNCODE` | District boundaries (UTF-8) |
| `Copernicus_DSM_COG_10_N2x_00_E120_00_DEM.tif` | pixel value | Surface elevation in metres (30 m pixels; includes buildings and trees) |

## Water level and discharge

| File | Key fields | Meaning |
| --- | --- | --- |
| `water_level/WRA_water_level_stations_22227.csv` | `basinidentifier` (station ID, e.g. `1650H006`), `observatoryname`, `rivername`, `locationbytwd97_xy`, `observationstatus` (現存 = active, 已廢 = closed), `alertlevel1/2` (m), `establishdate` | Water level station list |
| `river_discharge/WRA_discharge_stations_22223.csv` | same as above, plus `watershedarea` (km² above the station) | Discharge station list |
| `river_discharge/WRA_hydrological_yearbook_YYYY_water_level_discharge.pdf` | tables: 日平均水位 (daily mean level, m), 日平均流量 (daily mean discharge, m³/s), 懸移質 (suspended sediment, ppm and t/day) | Official quality-checked daily values, one table per station per year. The 新市 station (1650H006) has a drainage area of 146.46 km² |

## Rainfall and temperature

| File | Fields | Meaning |
| --- | --- | --- |
| `rainfall/NCDR_TCCIP_gridded_monthly_rain_Tainan.csv` | `YY` year, `MM` month, `WGS84_Lon`, `WGS84_Lat`, `RainValue` | Monthly rainfall total (mm) at the centre of each 0.05° grid cell, 1960–2024 |
| `other_environmental/NCDR_TCCIP_gridded_monthly_temperature_Tainan.csv` | as above, `TempValue` | Monthly mean air temperature (°C) |
| `rainfall/WRA_rain_gauge_stations_32729.csv` | `stationidentifier`, `observatoryname`, `x_3826`, `y_3826`, `disusestatus` | WRA rain gauge list (no readings) |
| `*_index_*.csv` | `資料下載網址` | Index files that list the per-county download links. They are kept because they are the original responses |

## Groundwater

| File | Fields | Meaning |
| --- | --- | --- |
| `other_environmental/WRA_groundwater_wells_32718.csv` | `wellidentifier`, `wellname`, `locationbytwd97`, `welldepth` (m), `establishdate`, `disusedate` (99999999 = still active) | Observation wells; one site often has several wells at different depths (1), (2), (3) |
| `other_environmental/WRA_groundwater_level_longterm_stats_32717.csv` | `wellidentifier`, `year`, `annualaveragedailywaterlevel` (m) | Multi-year statistics |
| `other_environmental/WRA_groundwater_level_annual_stats_22224.csv` | `wellidentifier`, `year`, annual max/min/mean | One year (2025) |
| `other_environmental/WRA_groundwater_quality_history_161086.csv` | `wellidentifier`, `samplingtime`, `*testitems` (e.g. `phtestitems`, `nh3_ntestitems`, `tdstestitems`) | Groundwater chemistry. `-999999` = not measured |

## Land use and urbanisation

| File | Fields | Meaning |
| --- | --- | --- |
| `land_use/NLSC_landuse_stats_township_*.csv` | `縣市`, `鄉鎮市區`, `面積單位` (公頃 = hectares), one column per land-use class | Area of each land-use class per district. The class codes changed between survey editions (95年版 → 104年版 → 108年版) |
| `land_use/ESA_WorldCover_10m_*_Map.tif` | pixel class: 10 tree, 20 shrub, 30 grass, 40 cropland, 50 built-up, 60 bare, 80 water, 90 wetland, 95 mangrove | 10 m land cover |
| `urbanisation/GHS_BUILT_S_E{year}_*.zip` | pixel value | Built-up surface (m²) inside each 100 m cell, for 1975, 1980 … 2020 |
| `urbanisation/GHS_POP_E{year}_*.zip` | pixel value | Modelled residents per 100 m cell |
| `urbanisation/DGBAS_census_..._2020_*.xml` | district, population, area, density | 2020 census resident population by district |
| `urbanisation/NDC_population_density_by_county_6326.csv` | `年`, `地區`, `年底人口數`, `人口密度` | County totals, 2024 only |

## Flooding

| File | Fields | Meaning |
| --- | --- | --- |
| `flooding_typhoon/NCDR_flood_disaster_points_recent5yr_130016.csv` | `year`, `X_97`, `Y_97` (EPSG:3826), `source` | One row per reported flooding location, 2021–2025 |

## Files made from the raw data (`processed/`, `metadata/`)

| File | Meaning |
| --- | --- |
| `processed/yanshui_basin_wgs84.geojson` | The official Yanshui basin polygon converted to longitude/latitude |
| `metadata/stations_vs_yanshui_basin.csv` | Every station or grid point near the basin: inside or outside, distance (km), suitability A–D |
| `metadata/yanshui_basin_district_share.csv` | Percentage of the basin area in each Tainan district |
| `metadata/dataset_inventory.csv` | Size, SHA-256, format and open-check of every raw file |
| `metadata/download_log.csv` | Every download attempt, including failures. API keys are redacted |
