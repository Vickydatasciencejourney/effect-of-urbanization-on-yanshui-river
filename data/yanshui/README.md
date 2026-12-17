# Guide to the Yanshui River data

The same tables are offered in two forms:

- `tables/*.csv`: one file for each table, for pandas, Excel or R
- `processed/yanshui.sqlite`: all tables in one database, for SQL

The study area is the official basin no. 1650 of the Water Resources Agency (404.5 km²). It holds two rivers: 鹽水溪 (290.5 km²) and 鹿耳門溪 (114.1 km²).

## Tables

| Table | Rows | What one row is | Years |
|---|---|---|---|
| `observations` | 35,155 | One measured value at one place and time | 1960 to 2024 |
| `stations` | 57 | One measuring place, with its position | |
| `parameters` | 16 | One kind of measurement and its unit | |
| `basin_monthly_rainfall` | 780 | Rain in one month, basin average (mm) | 1960 to 2024 |
| `basin_monthly_temperature` | 780 | Air temperature in one month, basin average (°C) | 1960 to 2024 |
| `monthly_discharge` | 264 | River flow in one month at 新市 (m³/s) | 2001 to 2023, no 2011 |
| `monthly_water_level` | 276 | Water level in one month at 新市 (m) | 2001 to 2023 |
| `yearly_summary` | 65 | Yearly rain and flow. Empty when months are missing | 1960 to 2024 |
| `sediment_samples` | 666 | Suspended solids in one river sample (mg/L) | 2001 to 2023 |
| `groundwater_quality` | 6,657 | One substance in one well sample | 1999 to 2025 |
| `built_up_area` | 10 | Built-up area of the basin (km²) | 1975 to 2020, every 5 years |
| `basin_population` | 10 | Residents of the basin, modelled | 1975 to 2020, every 5 years |
| `township_urbanisation` | 170 | Built-up area and residents of one township, only its part inside the basin | 1975 to 2020, every 5 years |
| `district_population_2020` | 37 | Census residents of one whole district | 2020 |
| `land_use` | 45 | Share of one land-use class, estimated from district totals | 5 surveys |
| `flood_reports` | 13 | Number of places reported as flooded, by year and source | 2021 to 2025 |
| `analysis_results` | 18 | One result, with its formula, reason and limits | |
| `sources` | 60 | One original file: provider, link, licence and fingerprint | |

### Codes in `observations`

| `param_code` | Meaning | Unit | `resolution` |
|---|---|---|---|
| `RAIN` | Rain at a 5 km grid point | mm | monthly |
| `AT` | Air temperature at a 5 km grid point | °C | monthly |
| `Q` | River discharge at 新市 | m³/s | daily |
| `WL` | River water level at 新市 | m | daily |

`value` is the cleaned number and `value_raw` is the text in the original file. A monthly value is dated on day 01.

### Quality flags (`qc_flag`)

| Flag | Meaning |
|---|---|
| `ok` | Passed the checks |
| `suspect` | Doubtful. Kept, but left out of averages |
| `impossible` | Outside what is physically possible. Kept, but never used |
| `unchecked` | Either no value (an empty cell), or a groundwater salt that could not be compared with conductivity |

One exception: three days of discharge are flagged `suspect` but still count in the monthly averages, because the official yearbook uses them too.

## Other files

| File | What it is |
|---|---|
| `processed/yanshui_basin_wgs84.geojson` | Official basin outline, opens in QGIS |
| `processed/xinshi_daily_discharge_2001_2023.csv` | Daily discharge at 新市 |
| `processed/map_layers.json`, `map_overlays.json` | Prepared layers for the dashboard maps |
| `metadata/data_sources.csv` | Every source considered, with links and licences |
| `metadata/data_dictionary.md` | Fields of the original files |
| `reports/cleaning_report.md` | Every cleaning step and how many rows it touched |
| `raw/*/*.csv` | The original files whose official source is updated over time, exactly as downloaded on 9 December 2026 |
| `reports/data_quality_report.md` | Known problems in the original files |

## Known limits

- **One flow gauge.** 新市 covers the upper 146 km² and not most of the city.
- **Water level at 新市 is uncertain from 2006.** At the same low flow, the level dropped suddenly by 0.83 m. The gauge or the channel may have changed. Do not read it as a trend.
- **Runoff is uncertain.** In 6 of 14 complete years, the river carried more water than the rain in its upstream area. The reason is not known.
- **Rainfall and temperature** are interpolated grids. They smooth out local storms.
- **Built-up area and population** are modelled from satellite images and census totals.
- **Groundwater** often holds natural salt, ammonia and arsenic near this coast, so a high value does not prove pollution. Different wells were sampled in different years.
- **Not included yet:** river oxygen and nutrients, daily rainfall, typhoons and sewer connection.

## Credits and licences

The cleaned tables are made from these sources. Please name the original source when you use them.

| Source | Used for | Licence |
|---|---|---|
| Water Resources Agency (WRA, 經濟部水利署) | Basin, rivers, stations, discharge, water level, suspended solids, groundwater | [Open Government Data License, Taiwan, 1.0](https://data.gov.tw/license) |
| NSTC TCCIP and NCDR (國家災害防救科技中心) | Rainfall and temperature grids, flood reports | Open Government Data License, Taiwan, 1.0 |
| NLSC, Ministry of the Interior (內政部國土測繪中心) | Township borders, land-use statistics | Open Government Data License, Taiwan, 1.0 |
| DGBAS (行政院主計總處) | 2020 census | Open Government Data License, Taiwan, 1.0 |
| European Commission, Joint Research Centre | Built-up area and population | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Copernicus DEM GLO-30 | Land height | Copernicus DEM licence, free with the notice below |

- GHSL built-up: Pesaresi, M. and others (2023). *GHS-BUILT-S R2023A*. European Commission, JRC. https://doi.org/10.2905/9F06F36F-4B11-47EC-ABB0-4F8B7B1D72EA
- GHSL population: Schiavina, M., Freire, S. and MacManus, K. (2023). *GHS-POP R2023A*. European Commission, JRC. https://doi.org/10.2905/2FF68A52-5B5B-4A22-8F40-C41DA8332CFE
- Land height: produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under COPERNICUS by the European Union and ESA; all rights reserved.

Changes made to the originals: only the part inside the basin was kept, units and dates were put in one form, missing codes became empty cells, and doubtful values were flagged. None of these organisations has checked or approved this project.

The maps on the dashboard also show pictures from NASA (Blue Marble), NLSC (aerial photos) and Terrain Tiles on AWS. These pictures are loaded from their services and are not stored here.
