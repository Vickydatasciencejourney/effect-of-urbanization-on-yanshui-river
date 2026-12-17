-- =====================================================================
-- Yanshui River Watershed Research Database (SQLite)
-- Project: Environmental impacts of urbanisation, Yanshui River, 2000-2025
-- Design: "long / tidy" format -> one row = one measured value
--   (station x date-time x parameter). New parameters or stations never
--   need new columns, so water quality, groundwater, rainfall, water level
--   and later land-use data all fit the same structure.
-- Created by:  src/analyst_agent/research_db.py (do not run by hand)
-- Based on projects/yanshui-watershed/sql/01_schema.sql, with additions:
--   * station type 'grid_point' and parameter 'RAIN'
--   * basin_monthly_rainfall   (basin average, made from observations)
--   * analysis_results         (every calculation shown on the dashboard)
-- =====================================================================

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------
-- 1. SOURCES: one row per downloaded raw file (provenance / citation)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sources (
    source_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name      TEXT NOT NULL UNIQUE,      -- name of the file in raw/
    provider       TEXT NOT NULL,             -- MOENV, WRA, CWA, NLSC, Tainan EPB ...
    dataset_name   TEXT,                      -- e.g. 河川水質監測資料
    url            TEXT,                      -- download URL / dataset page
    accessed_date  TEXT,                      -- ISO date you downloaded it (YYYY-MM-DD)
    license        TEXT,                      -- e.g. 政府資料開放授權條款-第1版
    sha256         TEXT,                      -- fingerprint: proves raw file unchanged
    notes          TEXT
);

-- ---------------------------------------------------------------------
-- 2. STATIONS: every monitoring point (water quality, well, rain, level)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stations (
    -- One row per place. Rainfall grid points have station_type = 'grid_point'.
    station_id     TEXT PRIMARY KEY,          -- official code (siteid / 站號)
    provider       TEXT NOT NULL,
    station_type   TEXT NOT NULL CHECK (station_type IN
                     ('water_quality','groundwater','rainfall','water_level','discharge','grid_point')),
    name_zh        TEXT,
    name_en        TEXT,
    river          TEXT,                      -- river or drain name
    basin          TEXT,                      -- basin name as given by provider
    county         TEXT,
    township       TEXT,
    lon            REAL,                      -- WGS84 / TWD97 lon-lat
    lat            REAL,
    twd97_x        REAL,                      -- TWD97 TM2 (EPSG:3826)
    twd97_y        REAL,
    elevation_m    REAL,
    in_basin       INTEGER CHECK (in_basin IN (0,1)),  -- 1 = inside official polygon
    subcatchment   TEXT,                      -- e.g. 柴頭港溪, 永康排水, upper_rural
    position       TEXT,                      -- upstream / midstream / downstream
    first_record   TEXT,                      -- filled automatically after loading
    last_record    TEXT,
    notes          TEXT                       -- relocation, method change, etc.
);

-- ---------------------------------------------------------------------
-- 3. PARAMETERS: dictionary of what is measured and in which unit
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS parameters (
    param_code     TEXT PRIMARY KEY,          -- DO, BOD5, COD, SS, NH3N, PH, WT, RPI, GWL ...
    name_zh        TEXT,
    name_en        TEXT,
    unit           TEXT,                      -- standard unit used in this database
    valid_min      REAL,                      -- physically possible minimum
    valid_max      REAL,                      -- physically possible maximum
    description    TEXT
);

-- ---------------------------------------------------------------------
-- 4. OBSERVATIONS: every single measured value (the core table)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS observations (
    obs_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id     TEXT NOT NULL REFERENCES stations(station_id),
    obs_datetime   TEXT NOT NULL,             -- ISO 8601, Taiwan time; a monthly value uses day 01: 'YYYY-MM-01'
    param_code     TEXT NOT NULL REFERENCES parameters(param_code),
    value          REAL,                      -- numeric value (NULL if not numeric)
    value_raw      TEXT,                      -- exactly as in the raw file ('<0.01', 'ND' ...)
    censored       INTEGER DEFAULT 0 CHECK (censored IN (0,1)), -- 1 = below detection limit
    resolution     TEXT CHECK (resolution IN
                     ('10min','hourly','daily','monthly','quarterly','annual')),
    qc_flag        TEXT DEFAULT 'unchecked' CHECK (qc_flag IN
                     ('unchecked','ok','suspect','outlier','impossible','duplicate','interpolated')),
    source_id      INTEGER REFERENCES sources(source_id),
    UNIQUE (station_id, obs_datetime, param_code, resolution)   -- blocks duplicates
);

CREATE INDEX IF NOT EXISTS idx_obs_station_param ON observations(station_id, param_code);
CREATE INDEX IF NOT EXISTS idx_obs_datetime      ON observations(obs_datetime);

-- ---------------------------------------------------------------------
-- 5. PERIODS: the five analytical periods of the project
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS periods (
    period_id      INTEGER PRIMARY KEY,
    label          TEXT,
    start_year     INTEGER,
    end_year       INTEGER
);

INSERT OR IGNORE INTO periods VALUES
  (1, 'P1 Historical baseline',          2000, 2005),
  (2, 'P2 Early development',            2006, 2010),
  (3, 'P3 Urbanisation changes',         2011, 2015),
  (4, 'P4 Environmental impact',         2016, 2020),
  (5, 'P5 Recent conditions',            2021, 2025);

-- ---------------------------------------------------------------------
-- 6. PROCESSING LOG: every transformation, for the methods chapter
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS processing_log (
    log_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_time       TEXT DEFAULT (datetime('now','localtime')),
    step           TEXT,                      -- e.g. 'load', 'qc_range', 'dedupe'
    table_name     TEXT,
    rows_affected  INTEGER,
    description    TEXT
);

-- ---------------------------------------------------------------------
-- 6b. BASIN MONTHLY RAINFALL: basin average, made from observations
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS basin_monthly_rainfall (
    -- Use this table for any rainfall question about the whole basin or watershed.
    -- One row per month. For anything per year, use yearly_summary instead.
    -- For seasons, use the season column. When listing months, show year and month.
    -- Do not count grid points here: they are rows in stations.
    year      INTEGER NOT NULL,
    month     INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    season    TEXT NOT NULL CHECK (season IN ('wet','dry')),  -- wet = May to October
    rain_mm   REAL,                 -- total rain in that month (mm), basin average
    n_points  INTEGER NOT NULL,     -- grid points with a value that month
    PRIMARY KEY (year, month)
);

-- ---------------------------------------------------------------------
-- 6b2. MONTHLY RIVER DISCHARGE at the 新市 gauge, made from daily observations
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS monthly_discharge (
    -- Use this table for any question about river discharge, streamflow or flow.
    -- One row per month at the Xinshi (新市) gauge. For anything per year, use yearly_summary instead.
    year        INTEGER NOT NULL,
    month       INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    season      TEXT NOT NULL CHECK (season IN ('wet','dry')),  -- wet = May to October
    mean_m3s    REAL,                -- average river discharge that month (m3/s); NULL if any day is missing
    max_m3s     REAL,                -- highest daily discharge that month (m3/s)
    runoff_mm   REAL,                -- the month's river water spread over the area upstream (mm)
    n_days      INTEGER NOT NULL,    -- days with a value
    PRIMARY KEY (year, month)
);

-- ---------------------------------------------------------------------
-- 6b2b. ONE ROW PER YEAR: rainfall and river discharge side by side
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS yearly_summary (
    -- Use this table for any question that compares years or asks about a whole year.
    -- A value is NULL when the year is incomplete, so a part-year is never compared with a full one.
    year            INTEGER PRIMARY KEY,
    total_rain_mm   REAL,   -- total rainfall in the year, basin average (mm)
    mean_flow_m3s   REAL    -- average river discharge in the year at the Xinshi gauge (m3/s)
);

-- ---------------------------------------------------------------------
-- 6b3. BUILT-UP AREA inside the basin, from GHSL satellite maps
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS built_up_area (
    -- Use this table for questions about urbanisation, built-up or urban area.
    -- One row every 5 years, 1975 to 2020.
    year              INTEGER PRIMARY KEY,
    built_up_km2      REAL NOT NULL,   -- built-up surface inside the basin (km2)
    percent_of_basin  REAL NOT NULL
);

-- ---------------------------------------------------------------------
-- 6b4. OTHER CLEANED DATASETS (made by clean_datasets.py)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS basin_monthly_temperature (
    -- Average air temperature over the basin, one row per month.
    year     INTEGER NOT NULL,
    month    INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    season   TEXT NOT NULL CHECK (season IN ('wet','dry')),
    mean_c   REAL,               -- degrees Celsius
    PRIMARY KEY (year, month)
);

CREATE TABLE IF NOT EXISTS monthly_water_level (
    -- Average river water level at the Xinshi (新市) gauge, one row per month.
    year          INTEGER NOT NULL,
    month         INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    season        TEXT NOT NULL CHECK (season IN ('wet','dry')),
    mean_level_m  REAL,          -- metres; NULL if any day is missing
    max_level_m   REAL,
    n_days        INTEGER NOT NULL,
    PRIMARY KEY (year, month)
);

CREATE TABLE IF NOT EXISTS sediment_samples (
    -- Suspended solids (suspended sediment) in the river at the Xinshi gauge.
    -- One row per sample, about 30 a year. Use only rows with qc_flag = 'ok'.
    sample_date      TEXT PRIMARY KEY,
    discharge_m3s    REAL NOT NULL,
    suspended_mg_l   REAL NOT NULL,   -- printed as ppm, which is about the same as mg/L
    load_t_per_day   REAL NOT NULL,
    qc_flag          TEXT NOT NULL CHECK (qc_flag IN ('ok','suspect'))
);

CREATE TABLE IF NOT EXISTS groundwater_quality (
    -- Groundwater samples from wells inside the basin. One row per well, date and substance.
    -- Use only rows with qc_flag = 'ok'. Use the median, because a few wells are salty.
    well_id      TEXT NOT NULL REFERENCES stations(station_id),
    site         TEXT NOT NULL,      -- place name, such as 永康
    well_depth_m REAL,
    sample_date  TEXT NOT NULL,
    substance    TEXT NOT NULL,      -- ammonia, nitrate, arsenic, conductivity, chloride, ph ...
    value        REAL,
    unit         TEXT NOT NULL,
    value_raw    TEXT,
    qc_flag      TEXT NOT NULL CHECK (qc_flag IN ('ok','suspect','impossible','unchecked')),
    qc_reason    TEXT,
    PRIMARY KEY (well_id, sample_date, substance)
);

CREATE TABLE IF NOT EXISTS basin_population (
    -- Residents inside the basin, modelled by GHSL, one row every 5 years.
    year       INTEGER PRIMARY KEY,
    residents  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS township_urbanisation (
    -- The part of each township INSIDE the basin, from the GHSL maps, every 5 years.
    district      TEXT NOT NULL,          -- Chinese name
    district_en   TEXT NOT NULL,
    year          INTEGER NOT NULL,
    area_km2      REAL NOT NULL,          -- area inside the basin, counted in 100 m squares
    built_up_km2  REAL NOT NULL,
    residents     REAL NOT NULL,          -- modelled, not counted
    PRIMARY KEY (district, year)
);

CREATE TABLE IF NOT EXISTS district_population_2020 (
    district          TEXT PRIMARY KEY,   -- 2020 census, whole district
    residents         INTEGER NOT NULL,
    area_km2          REAL NOT NULL,
    percent_in_basin  REAL NOT NULL       -- share of the district that lies in the basin
);

CREATE TABLE IF NOT EXISTS land_use (
    -- Land use in the basin, estimated from district totals. One row per survey and class.
    survey            TEXT NOT NULL,      -- survey years, such as 2006-2015
    class_name        TEXT NOT NULL,      -- agriculture, forest, transport, water, buildings ...
    area_km2          REAL NOT NULL,
    percent_of_basin  REAL NOT NULL,
    PRIMARY KEY (survey, class_name)
);

CREATE TABLE IF NOT EXISTS flood_reports (
    -- Places inside the basin reported as flooded. Reports, not measurements.
    year    INTEGER NOT NULL,
    source  TEXT NOT NULL,
    places  INTEGER NOT NULL,
    PRIMARY KEY (year, source)
);

-- ---------------------------------------------------------------------
-- 6b5. CLEANING LOG: what was changed, flagged or left out, and why
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cleaning_logs (
    log_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset        TEXT NOT NULL,
    problem        TEXT NOT NULL,
    rows_affected  INTEGER NOT NULL,
    action         TEXT NOT NULL,
    reason         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cleaning_summary (
    dataset    TEXT PRIMARY KEY,
    raw_files  INTEGER NOT NULL,
    rows_raw   INTEGER NOT NULL,     -- rows read from the raw files
    rows_used  INTEGER NOT NULL,     -- rows about the basin
    usable     INTEGER NOT NULL,     -- values that passed the checks
    missing    INTEGER NOT NULL,
    flagged    INTEGER NOT NULL      -- kept, but not used in the analysis
);

-- ---------------------------------------------------------------------
-- 6c. ANALYSIS RESULTS: one row per calculation, shown on the dashboard
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis_results (
    result_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    result_key   TEXT NOT NULL,     -- short name; the newest row per key is shown
    title        TEXT NOT NULL,
    value        REAL,              -- a single-number result
    unit         TEXT,
    series_json  TEXT,              -- or a list result: {"labels": [...], "values": [...]}
    finding      TEXT,              -- what the result says, in one or two sentences
    formula      TEXT NOT NULL,
    why          TEXT NOT NULL,     -- why it matters scientifically
    inputs       TEXT NOT NULL,     -- tables, columns and period used
    limitations  TEXT NOT NULL,
    created_by   TEXT NOT NULL,     -- which script or person made it
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS analysis_result_sources (
    result_id  INTEGER NOT NULL REFERENCES analysis_results(result_id),
    source_id  INTEGER NOT NULL REFERENCES sources(source_id),
    PRIMARY KEY (result_id, source_id)
);

-- ---------------------------------------------------------------------
-- 7. STARTER PARAMETER DICTIONARY (edit units after inspecting raw files)
-- ---------------------------------------------------------------------
INSERT OR IGNORE INTO parameters VALUES
  ('DO',   '溶氧量',       'Dissolved oxygen',            'mg/L',   0,   20,   NULL),
  ('BOD5', '生化需氧量',   'Biochemical oxygen demand',   'mg/L',   0,   NULL, NULL),
  ('COD',  '化學需氧量',   'Chemical oxygen demand',      'mg/L',   0,   NULL, NULL),
  ('SS',   '懸浮固體',     'Suspended solids',            'mg/L',   0,   NULL, NULL),
  ('NH3N', '氨氮',         'Ammonia nitrogen',            'mg/L',   0,   NULL, NULL),
  ('NO3N', '硝酸鹽氮',     'Nitrate nitrogen',            'mg/L',   0,   NULL, NULL),
  ('TP',   '總磷',         'Total phosphorus',            'mg/L',   0,   NULL, NULL),
  ('PH',   '氫離子濃度指數','pH',                         '-',      0,   14,   NULL),
  ('WT',   '水溫',         'Water temperature',           'degC',   0,   45,   NULL),
  ('EC',   '導電度',       'Electrical conductivity',     'uS/cm',  0,   NULL, NULL),
  ('RPI',  '河川污染指數', 'River Pollution Index',       '-',      1,   10,   NULL),
  ('RAIN', '降雨量',       'Monthly rainfall total',      'mm',     0,   NULL, '5 km grid, interpolated from gauges'),
  ('Q',    '日平均流量',   'River discharge, daily mean', 'm3/s',   0,   NULL, 'WRA Hydrological Yearbook'),
  ('AT',   '氣溫',         'Air temperature',             'degC',  -5,   45,   'Monthly mean, 5 km grid'),
  ('WL',   '河川水位',     'River water level, daily mean','m',      NULL,NULL, 'WRA Hydrological Yearbook'),
  ('GWL',  '地下水位',     'Groundwater level',           'm',      NULL,NULL, 'datum to confirm from raw file');

-- ---------------------------------------------------------------------
-- 8. USEFUL VIEWS
-- ---------------------------------------------------------------------

-- Clean data only (what analysis should use)
CREATE VIEW IF NOT EXISTS v_clean AS
SELECT o.*, CAST(substr(o.obs_datetime,1,4) AS INTEGER) AS year,
       CAST(substr(o.obs_datetime,6,2) AS INTEGER) AS month,
       CASE WHEN CAST(substr(o.obs_datetime,6,2) AS INTEGER) BETWEEN 5 AND 10
            THEN 'wet' ELSE 'dry' END AS season
FROM observations o
WHERE o.qc_flag IN ('ok','unchecked');

-- Completeness: number of values per station x parameter x year
CREATE VIEW IF NOT EXISTS v_completeness AS
SELECT station_id, param_code,
       CAST(substr(obs_datetime,1,4) AS INTEGER) AS year,
       COUNT(*) AS n_values,
       SUM(censored) AS n_censored
FROM observations
GROUP BY station_id, param_code, year;

-- Period summary: median and spread per station x parameter x period
CREATE VIEW IF NOT EXISTS v_period_summary AS
SELECT c.station_id, c.param_code, p.label AS period,
       COUNT(*) AS n, AVG(c.value) AS mean_value,
       MIN(c.value) AS min_value, MAX(c.value) AS max_value
FROM v_clean c
JOIN periods p ON c.year BETWEEN p.start_year AND p.end_year
GROUP BY c.station_id, c.param_code, p.period_id;
