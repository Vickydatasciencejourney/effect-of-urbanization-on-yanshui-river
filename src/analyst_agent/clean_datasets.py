"""Clean the remaining raw datasets and load them into the research database.

Rules followed for every dataset:
  * Raw files are only read. Cleaned copies go to processed/cleaned/.
  * A missing value stays missing. Nothing is filled in or interpolated.
  * A doubtful value is kept and flagged, with the reason, and left out of the
    analysis. It is not deleted.
  * Every change is written to the cleaning_logs table and the cleaning report.

Run after river_analysis, from the project folder:
    PYTHONPATH=src "../../Downloads/hydrodynamic of wave/river yenshui raw data/research_data/.venv/bin/python" -m analyst_agent.clean_datasets
"""

import calendar
import json
import re
import sqlite3
import sys
import xml.etree.ElementTree as ElementTree

import numpy as np
import pandas as pd

from analyst_agent.built_up import inside_polygon, measure_population
from analyst_agent.db import DatabaseError, connect
from analyst_agent.research_db import (
    GRID_DATASET, add_source, load_config, read_csv_dicts, verify_fingerprint,
)
from analyst_agent.river_analysis import FIRST_YEAR, LAST_YEAR, STATION
from analyst_agent.yearbook import extract_daily_table, extract_sediment

# Groundwater: column in the raw file -> (name, unit). Others are mostly empty.
SUBSTANCES = {
    "phtestitems": ("ph", "pH"), "temptestitems": ("temperature", "degC"),
    "ectestitems": ("conductivity", "uS/cm"), "cltestitems": ("chloride", "mg/L"),
    "natestitems": ("sodium", "mg/L"), "ktestitems": ("potassium", "mg/L"),
    "catestitems": ("calcium", "mg/L"), "mgtestitems": ("magnesium", "mg/L"),
    "so4testitems": ("sulfate", "mg/L"), "nh3_ntestitems": ("ammonia", "mg/L"),
    "no3_ntestitems": ("nitrate", "mg/L"), "asotestitems": ("arsenic", "mg/L"),
    "fetestitems": ("iron", "mg/L"), "mntestitems": ("manganese", "mg/L"),
    "toctestitems": ("organic_carbon", "mg/L"),
}
MAJOR_IONS = ["calcium", "magnesium", "sodium", "potassium", "chloride", "sulfate"]
# mg/L that carry one unit of electric charge (atomic weight / charge).
CATION_WEIGHTS = {"calcium": 20.04, "magnesium": 12.15, "sodium": 22.99, "potassium": 39.10}
# Years in which ammonia and nitrate look swapped when each well is compared with
# its own other years (2006: 10 of 11 wells fit better swapped; 2018: 6 of 12).
SWAPPED_NITROGEN_YEARS = {2006, 2018}

LAND_CLASSES = {
    "01": "agriculture", "02": "forest", "03": "transport", "04": "water", "05": "buildings",
    "06": "public facilities", "07": "recreation", "08": "mining and salt", "09": "other",
}
URBAN_CLASSES = ["transport", "buildings", "public facilities", "recreation"]


class CleaningLog:
    """Collects what was done to each dataset."""

    def __init__(self):
        self.entries, self.summaries = [], []

    def add(self, dataset, problem, rows, action, reason):
        self.entries.append((dataset, problem, int(rows), action, reason))

    def summary(self, dataset, files, raw, used, usable, missing, flagged):
        self.summaries.append(tuple([dataset, *map(int, (files, raw, used, usable, missing, flagged))]))


def season(month):
    return "wet" if 5 <= month <= 10 else "dry"


# --- Temperature ------------------------------------------------------------

def clean_temperature(config, log):
    """Monthly air temperature at the grid points inside the basin."""
    points = {p["station_id"] for p in read_csv_dicts(config["grid_points"])
              if p["dataset"] == GRID_DATASET and p["inside_yanshui_basin"] == "True"}
    raw = pd.read_csv(config["temperature"], dtype=str, encoding="utf-8-sig", keep_default_na=False)
    raw["station_id"] = raw["WGS84_Lon"] + "_" + raw["WGS84_Lat"]
    data = raw[raw["station_id"].isin(points)].copy()
    if set(data["station_id"]) != points:
        raise DatabaseError("Some grid points have no temperature data.")
    is_missing = data["TempValue"].str.upper().isin(["", "NAN"])
    data["value"] = pd.to_numeric(data["TempValue"].where(~is_missing))
    data["year"], data["month"] = data["YY"].astype(int), data["MM"].astype(int)
    if data.duplicated(["station_id", "year", "month"]).any():
        raise DatabaseError("The temperature file repeats a grid point and month.")
    data["qc_flag"] = np.where(is_missing, "unchecked",
                               np.where(data["value"].between(-5, 45), "ok", "impossible"))
    log.add("Temperature", "Grid points outside the basin", len(raw) - len(data), "Not loaded",
            "Only the 12 points inside the official basin outline describe this river.")
    log.summary("Temperature", 1, len(raw), len(data), (data["qc_flag"] == "ok").sum(),
                is_missing.sum(), (data["qc_flag"] == "impossible").sum())
    return data[["station_id", "year", "month", "value", "TempValue", "qc_flag"]]


# --- River water level and suspended sediment -------------------------------

def read_river_books(config, log):
    """Daily water level and sediment samples at 新市 from all yearbooks."""
    levels, samples, checks, misfits = [], [], 0, 0
    for year in range(FIRST_YEAR, LAST_YEAR + 1):
        path = config["yearbook_folder"] / (
            f"WRA_hydrological_yearbook_{year}_water_level_discharge.pdf")
        verify_fingerprint(config, path)
        table, matched = extract_daily_table(path, year, "level")
        if table is None:
            raise DatabaseError(f"No water level table was found for {year}.")
        checks += matched
        levels += [(f"{year}-{m:02d}-{d:02d}", value, text) for m, d, value, text in table]
        for month, day, flow, ppm, load, load_ok in extract_sediment(path, year) or []:
            misfits += not load_ok
            samples.append((f"{year}-{month:02d}-{day:02d}", flow, ppm, load,
                            "ok" if ppm > 0 and load_ok else "suspect"))
    level = pd.DataFrame(levels, columns=["date", "value", "value_raw"])
    sediment = pd.DataFrame(samples, columns=["date", "discharge", "ppm", "load", "qc_flag"])
    if sediment.duplicated("date").any():
        raise DatabaseError("Two sediment samples share one date.")
    missing = level["value"].isna().sum()
    files = LAST_YEAR - FIRST_YEAR + 1
    log.add("River water level", "Days marked '*' in the yearbook", missing, "Kept as missing",
            "The gauge was not working. Filling the gap would invent data.")
    log.add("River water level", "Printed 10-day and monthly figures compared", checks,
            "All matched our numbers", "Proves the PDF tables were read correctly.")
    log.summary("River water level", files, len(level), len(level), len(level) - missing, missing, 0)
    zero = (sediment["ppm"] == 0).sum()
    log.add("Suspended solids", "Concentration printed as 0.00", zero, "Flagged suspect",
            "Zero is printed even during large floods, so it means 'not measured', not clean water.")
    log.add("Suspended solids", "Printed load does not fit discharge x concentration", misfits,
            "Flagged suspect", "load = discharge x concentration x 0.0864, so a misfit means a misprint.")
    log.summary("Suspended solids", files, len(sediment), len(sediment),
                (sediment["qc_flag"] == "ok").sum(), 0, (sediment["qc_flag"] != "ok").sum())
    return level, sediment


# --- Groundwater ------------------------------------------------------------

def clean_groundwater(raw, log):
    """Check groundwater samples. Returns one row per well, date and substance.

    The main test uses physics: dissolved salts carry electricity, so
    conductivity should be about 100 x the positive charge of the salts. When
    the two disagree by more than double, one of them has a wrong unit.
    """
    name = "Groundwater quality"
    if raw.duplicated(["wellidentifier", "samplingtime"]).any():
        raise DatabaseError("Two groundwater samples share one well and date.")
    texts = raw[list(SUBSTANCES)].rename(columns={k: v[0] for k, v in SUBSTANCES.items()})
    values = texts.apply(pd.to_numeric, errors="coerce")
    if (values.isna() & texts.notna()).any(axis=None):
        raise DatabaseError("The groundwater file holds text that is not a number.")
    coded = values <= -999999
    values = values.mask(coded)
    log.add(name, "Missing-value code -999999", coded.sum().sum(), "Changed to missing",
            "The source uses this number to mean 'not measured'.")
    flags = pd.DataFrame("ok", index=values.index, columns=values.columns)
    reasons = pd.DataFrame("", index=values.index, columns=values.columns)

    def mark(rows, columns, flag, problem, reason, action=None):
        """Flag values that are present and still 'ok'. Writes one log line."""
        count = 0
        for column in columns:
            hit = rows & values[column].notna() & (flags[column] == "ok")
            flags.loc[hit, column], reasons.loc[hit, column] = flag, problem
            count += hit.sum()
        log.add(name, problem, count, action or f"Flagged {flag}", reason)

    negative = values < 0
    count = negative.sum().sum()
    flags, reasons = flags.mask(negative, "impossible"), reasons.mask(negative, "Negative value")
    log.add(name, "Negative concentration", count, "Flagged impossible",
            "A concentration cannot be below zero.")

    charge = sum(values[ion] / weight for ion, weight in CATION_WEIGHTS.items())
    expected = charge * 100
    wrong_unit = (values["conductivity"] < 200) & (
        values["conductivity"] * 1000 / expected).between(0.5, 2)
    values.loc[wrong_unit, "conductivity"] *= 1000
    reasons.loc[wrong_unit, "conductivity"] = "Converted from mS/cm to uS/cm"
    log.add(name, "Conductivity given in mS/cm instead of uS/cm", wrong_unit.sum(),
            "Multiplied by 1,000", "After converting, it agrees with the dissolved salts.")

    year = raw["samplingtime"].str[:4].astype(int)
    mark(values["conductivity"].isin([19999, 20000]), ["conductivity"], "suspect",
         "Conductivity stuck at the meter's limit (20,000)",
         "The real value is higher than the meter could show.")
    mark(values["potassium"] > values["sodium"], ["sodium", "potassium"], "suspect",
         "Sodium and potassium look swapped",
         "Potassium is far above sodium, which natural groundwater does not show. "
         "All 7 samples from 2024 look this way.")
    ratio = values["conductivity"] / expected
    usable = flags["conductivity"] == "ok"
    mark(usable & (ratio > 2), MAJOR_IONS, "suspect", "Dissolved salts too low for the conductivity",
         "Probably a different unit (meq/L), mostly in 2001. The true unit cannot be proved, "
         "so the values are not converted.")
    mark(usable & (ratio < 0.5), ["conductivity"], "suspect",
         "Conductivity too low for the dissolved salts",
         "The salts would conduct at least twice as much electricity.")
    mark(year.isin(SWAPPED_NITROGEN_YEARS), ["ammonia", "nitrate"], "suspect",
         "Ammonia and nitrate look swapped in 2006 and 2018",
         "In 2006, 10 of 11 comparable wells match their own other years only if the two columns "
         "are exchanged; in 2018, 6 of 12 do.")
    mark(values["arsenic"] > 10, ["arsenic"], "suspect", "Arsenic above 10 mg/L",
         "Other years are near 0.1 mg/L, so these are probably in micrograms.")
    # Salts that could not be compared with conductivity are honest but untested.
    untested = ratio.isna()
    for ion in MAJOR_IONS:
        flags.loc[untested & values[ion].notna() & (flags[ion] == "ok"), ion] = "unchecked"
    flags = flags.mask(values.isna(), "unchecked")

    long = pd.DataFrame({
        "well_id": np.repeat(raw["wellidentifier"].to_numpy(), len(values.columns)),
        "date": np.repeat(raw["samplingtime"].str[:10].to_numpy(), len(values.columns)),
        "substance": np.tile(values.columns.to_numpy(), len(values)),
        "value": values.to_numpy().ravel(), "value_raw": texts.to_numpy().ravel(),
        "qc_flag": flags.to_numpy().ravel(), "qc_reason": reasons.to_numpy().ravel(),
    })
    return long


def load_groundwater_file(config, log):
    wells = {p["station_id"]: p for p in read_csv_dicts(config["grid_points"])
             if p["dataset"] == "WRA groundwater well" and p["inside_yanshui_basin"] == "True"}
    raw = pd.read_csv(config["groundwater"], dtype=str, encoding="utf-8-sig")
    inside = raw[raw["wellidentifier"].isin(wells)].reset_index(drop=True)
    log.add("Groundwater quality", "Samples from wells outside the basin", len(raw) - len(inside),
            "Not loaded", "The file covers all of Taiwan.")
    data = clean_groundwater(inside, log)
    data = data[data["value_raw"].notna()]  # empty cells: the test was never done
    bad = data["qc_flag"].isin(["suspect", "impossible"])
    log.summary("Groundwater quality", 1, len(raw), len(inside),
                (data["value"].notna() & ~bad).sum(), data["value"].isna().sum(), bad.sum())
    return data, wells


# --- Population, land use and floods ----------------------------------------

def clean_census(config, log):
    """2020 census population by district, with the share of each district in the basin."""
    text = config["census"].read_text(encoding="utf-8").lstrip("\ufeff")
    rows = []
    for record in ElementTree.fromstring(text):
        # Some names are printed with wide spaces inside, such as "東　區".
        cells = [re.sub(r"\s", "", child.text or "") for child in record]
        if cells[0].endswith("區") and cells[1]:
            rows.append((cells[0], int(cells[1]), float(cells[4])))
    if len(rows) != 37:
        raise DatabaseError(f"The census file has {len(rows)} districts, expected 37.")
    in_basin = {r["district"]: float(r["approx_km2_in_basin"])
                for r in read_csv_dicts(config["district_share"]) if r["district"].endswith("區")}
    table = pd.DataFrame(rows, columns=["district", "residents", "area_km2"])
    if not set(in_basin) <= set(table["district"]):
        raise DatabaseError("A basin district is missing from the census file.")
    log.add("Census 2020", "Wide spaces around or inside district names", len(rows), "Removed",
            "Otherwise 東區, 南區 and 北區 would not match the other files.")
    table["percent_in_basin"] = (100 * table["district"].map(in_basin).fillna(0)
                                 / table["area_km2"]).clip(upper=100).round(1)
    used = (table["percent_in_basin"] > 0).sum()
    log.summary("Census 2020", 1, len(rows), used, used, 0, 0)
    return table


def clean_land_use(config, log):
    """Land use in the basin for each survey, grouped into nine main classes.

    The files give totals for whole districts. We assume each class is spread
    evenly inside a district, so the basin figures are estimates.
    """
    in_basin = {r["district"]: float(r["approx_km2_in_basin"])
                for r in read_csv_dicts(config["district_share"]) if r["district"].endswith("區")}
    tables, totals, raw_rows = [], {}, 0
    paths = sorted(config["land_use_folder"].glob("NLSC_landuse_stats_township_*.csv"))
    for path in paths:
        verify_fingerprint(config, path)
        survey = re.search(r"township_(\d{4}-\d{4})_", path.name).group(1)
        raw = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
        raw_rows += len(raw)
        county, district, unit = raw.columns[:3]
        tainan = raw[raw[county].isin(["臺南市", "台南市"])].set_index(district)
        if set(tainan[unit]) != {"公頃"} or not set(in_basin) <= set(tainan.index):
            raise DatabaseError(f"{path.name}: unexpected unit or missing district.")
        areas = tainan[raw.columns[3:]].astype(float) / 100  # hectares to km2
        # The first two digits of the class code are the main class.
        codes = [re.search(r"\d{2}", column).group() for column in areas.columns]
        grouped = areas.T.groupby(codes).sum().T.rename(columns=LAND_CLASSES)
        if set(grouped.columns) != set(LAND_CLASSES.values()) or (areas < 0).any(axis=None):
            raise DatabaseError(f"{path.name}: unexpected land-use classes or values.")
        totals[survey] = grouped.sum(axis=1)
        share = pd.Series(in_basin) / totals[survey].loc[list(in_basin)]
        basin = grouped.loc[list(in_basin)].mul(share, axis=0).sum()
        tables.append(pd.DataFrame({"survey": survey, "class_name": basin.index,
                                    "area_km2": basin.to_numpy(),
                                    "percent": (100 * basin / basin.sum()).to_numpy()}))
    check = pd.DataFrame(totals)
    if ((check.max(axis=1) - check.min(axis=1)) / check.mean(axis=1)).max() > 0.01:
        raise DatabaseError("District areas differ between land-use surveys.")
    log.add("Land use", "Class names changed between surveys", len(paths),
            "Grouped into 9 main classes", "Only the main classes can be compared across surveys.")
    log.add("Land use", "Figures are for whole districts, not the basin", len(in_basin),
            "Scaled by the share of each district inside the basin",
            "This assumes land use is spread evenly in a district, so results are estimates.")
    used = len(paths) * len(in_basin)
    log.summary("Land use", len(paths), raw_rows, used, used, 0, 0)
    return pd.concat(tables, ignore_index=True)


def clean_floods(config, log):
    """Count the places reported as flooded inside the basin."""
    raw = pd.read_csv(config["floods"], dtype=str, encoding="utf-8-sig")
    data = raw.assign(x=raw["X_97"].astype(float), y=raw["Y_97"].astype(float))
    # The outline is in longitude and latitude, so convert the places to match.
    ring = json.loads(config["basin_boundary"].read_text(encoding="utf-8"))
    ring = [tuple(p) for p in ring["features"][0]["geometry"]["coordinates"][0]]
    lon, lat = twd97_to_lonlat(data["x"].to_numpy(), data["y"].to_numpy())
    inside = data[inside_polygon(lon, lat, ring)]
    unique = inside.drop_duplicates(["year", "source", "X_97", "Y_97"])
    log.add("Flood reports", "Places outside the basin", len(raw) - len(inside), "Not counted",
            "The file covers all of Taiwan.")
    log.add("Flood reports", "Same place, year and source listed again", len(inside) - len(unique),
            "Counted once", "We count flooded places, not the number of messages about them.")
    log.summary("Flood reports", 1, len(raw), len(inside), len(unique), 0, 0)
    counts = unique.groupby(["year", "source"]).size().reset_index(name="places")
    return counts.astype({"year": int})


def twd97_to_lonlat(x, y):
    """Convert Taiwan's TWD97 metres (EPSG:3826) to longitude and latitude."""
    a, f = 6378137.0, 1 / 298.257222101
    e2, k0 = f * (2 - f), 0.9999
    mu = y / k0 / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - np.sqrt(1 - e2)) / (1 + np.sqrt(1 - e2))
    p = (mu + (3 * e1 / 2 - 27 * e1**3 / 32) * np.sin(2 * mu)
         + (21 * e1**2 / 16 - 55 * e1**4 / 32) * np.sin(4 * mu)
         + (151 * e1**3 / 96) * np.sin(6 * mu))
    ep2 = e2 / (1 - e2)
    c, t = ep2 * np.cos(p)**2, np.tan(p)**2
    n = a / np.sqrt(1 - e2 * np.sin(p)**2)
    r = a * (1 - e2) / (1 - e2 * np.sin(p)**2)**1.5
    d = (x - 250000) / (n * k0)
    lat = p - n * np.tan(p) / r * (d**2 / 2 - (5 + 3 * t + 10 * c - 4 * c**2 - 9 * ep2) * d**4 / 24)
    lon = (d - (1 + 2 * t + c) * d**3 / 6) / np.cos(p)
    return 121 + np.degrees(lon), np.degrees(lat)


# --- Saving -----------------------------------------------------------------

def monthly_level(level):
    """Monthly averages; a month with a missing day has no average."""
    rows = []
    stamp = level["date"].str[:7]
    for key, values in level["value"].groupby(stamp):
        year, month = int(key[:4]), int(key[5:])
        good = values.dropna()
        full = len(good) == calendar.monthrange(year, month)[1]
        rows.append((year, month, season(month), float(good.mean()) if full else None,
                     float(good.max()) if full else None, len(good)))
    return rows


def none_if_nan(value):
    return None if pd.isna(value) else value


def save_everything(conn, config, log, data):
    """Write all cleaned data in one all-or-nothing save."""
    def source(path):
        relative = path.relative_to(config["root"]).as_posix()
        found = conn.execute("SELECT source_id FROM sources WHERE file_name = ?", (relative,)).fetchone()
        return found[0] if found else add_source(conn, config, path, verify_fingerprint(config, path))

    temperature = data["temperature"]
    temperature_source = source(config["temperature"])
    conn.executemany(
        "INSERT INTO observations (station_id, obs_datetime, param_code, value, value_raw,"
        " resolution, qc_flag, source_id) VALUES (?, ?, 'AT', ?, ?, 'monthly', ?, ?)",
        [(r.station_id, f"{r.year}-{r.month:02d}-01", none_if_nan(r.value), r.TempValue, r.qc_flag,
          temperature_source) for r in temperature.itertuples()])
    good = temperature["value"].where(temperature["qc_flag"] == "ok")
    points = temperature["station_id"].nunique()
    for (year, month), values in good.groupby([temperature["year"], temperature["month"]]):
        conn.execute("INSERT INTO basin_monthly_temperature VALUES (?, ?, ?, ?)",
                     (year, month, season(month),
                      float(values.mean()) if values.notna().sum() == points else None))

    for year in range(FIRST_YEAR, LAST_YEAR + 1):  # includes 2011, which has no discharge
        book = config["yearbook_folder"] / f"WRA_hydrological_yearbook_{year}_water_level_discharge.pdf"
        book_source, prefix = source(book), str(year)
        conn.executemany(
            "INSERT INTO observations (station_id, obs_datetime, param_code, value, value_raw,"
            " resolution, qc_flag, source_id) VALUES (?, ?, 'WL', ?, ?, 'daily', ?, ?)",
            [(STATION, r.date, none_if_nan(r.value), r.value_raw,
              "unchecked" if pd.isna(r.value) else "ok", book_source)
             for r in data["level"][data["level"]["date"].str.startswith(prefix)].itertuples()])
    conn.executemany("INSERT INTO monthly_water_level VALUES (?, ?, ?, ?, ?, ?)",
                     monthly_level(data["level"]))
    conn.executemany("INSERT INTO sediment_samples VALUES (?, ?, ?, ?, ?)",
                     data["sediment"].itertuples(index=False, name=None))

    groundwater, wells = data["groundwater"], data["wells"]
    source(config["groundwater"])
    used = set(groundwater["well_id"])
    depth = {w: float(re.search(r"depth_m=([\d.]+)", wells[w]["notes"]).group(1)) for w in used}
    conn.executemany(
        "INSERT INTO stations (station_id, provider, station_type, name_zh, basin, lon, lat,"
        " twd97_x, twd97_y, in_basin, notes) VALUES (?, 'WRA', 'groundwater', ?, '鹽水溪', ?, ?, ?, ?, 1, ?)",
        [(w, wells[w]["station_name"], float(wells[w]["lon"]), float(wells[w]["lat"]),
          float(wells[w]["twd97_x"]), float(wells[w]["twd97_y"]), wells[w]["notes"]) for w in sorted(used)])
    units = {name: unit for name, unit in SUBSTANCES.values()}
    conn.executemany(
        "INSERT INTO groundwater_quality VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(r.well_id, wells[r.well_id]["station_name"].split("(")[0], depth[r.well_id], r.date,
          r.substance, none_if_nan(r.value), units[r.substance], r.value_raw, r.qc_flag,
          r.qc_reason or None) for r in groundwater.itertuples()])

    for path in data["population_files"]:
        source(path)
    conn.executemany("INSERT INTO basin_population VALUES (?, ?)", data["population"])
    source(config["census"])
    conn.executemany("INSERT INTO district_population_2020 VALUES (?, ?, ?, ?)",
                     data["census"].itertuples(index=False, name=None))
    for path in sorted(config["land_use_folder"].glob("NLSC_landuse_stats_township_*.csv")):
        source(path)
    conn.executemany("INSERT INTO land_use VALUES (?, ?, ?, ?)",
                     data["land_use"].itertuples(index=False, name=None))
    source(config["floods"])
    conn.executemany("INSERT INTO flood_reports VALUES (?, ?, ?)",
                     data["floods"].itertuples(index=False, name=None))
    conn.executemany("INSERT INTO cleaning_logs (dataset, problem, rows_affected, action, reason)"
                     " VALUES (?, ?, ?, ?, ?)", log.entries)
    conn.executemany("INSERT INTO cleaning_summary VALUES (?, ?, ?, ?, ?, ?, ?)", log.summaries)


def log_rain_and_discharge(conn, log):
    """Put the two datasets loaded earlier into the same cleaning record."""
    for name, code, raw_rows, files in (("Rainfall", "RAIN", None, 1), ("River discharge", "Q", None, None)):
        total, usable, missing, flagged = conn.execute(
            "SELECT COUNT(*), SUM(qc_flag = 'ok'), SUM(value IS NULL),"
            " SUM(qc_flag IN ('suspect','impossible')) FROM observations WHERE param_code = ?", (code,)
        ).fetchone()
        if code == "RAIN":
            note = conn.execute("SELECT description FROM processing_log WHERE step = 'load'"
                                " ORDER BY log_id LIMIT 1").fetchone()[0]
            raw_rows = int(re.match(r"(\d+) rows in the raw file", note).group(1))
            log.add(name, "Grid points outside the basin", raw_rows - total, "Not loaded",
                    "Only the points inside the official basin outline describe this river.")
        else:
            raw_rows = total
            files = conn.execute("SELECT COUNT(DISTINCT source_id) FROM observations"
                                 " WHERE param_code = 'Q'").fetchone()[0]
            log.add(name, "Days marked '*' in the yearbook", missing, "Kept as missing",
                    "The gauge was not working. Filling the gap would invent data.")
            log.add(name, "Days the yearbook's notes call faulty", flagged,
                    "Flagged suspect, still used in the averages",
                    "The yearbook prints a value and uses it in its own averages.")
        log.summary(name, files, raw_rows, total, usable, missing, flagged)


def write_outputs(config, log, data):
    """Save cleaned copies as CSV and write the cleaning report."""
    folder = config["cleaned_folder"]
    folder.mkdir(parents=True, exist_ok=True)
    tables = {
        "temperature_basin_monthly": data["temperature"], "water_level_xinshi_daily": data["level"],
        "suspended_solids_xinshi": data["sediment"], "groundwater_quality_basin": data["groundwater"],
        "population_basin": pd.DataFrame(data["population"], columns=["year", "residents"]),
        "census_2020_districts": data["census"], "land_use_basin": data["land_use"],
        "flood_reports_basin": data["floods"],
    }
    for name, table in tables.items():
        table.to_csv(folder / f"{name}.csv", index=False, encoding="utf-8-sig")

    lines = ["# Cleaning report", "",
             "Made by `clean_datasets.py`. Raw files were only read. Nothing was filled in or deleted:",
             "doubtful values are kept, flagged and left out of the analysis.", "",
             "## Before and after", "",
             "| Dataset | Raw files | Rows in raw files | Rows for the basin | Usable values | Missing | Flagged |",
             "|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(map(str, row)) + " |" for row in log.summaries]
    lines += ["", "## Every change and check", "",
              "| Dataset | What was found | Count | What was done | Why |", "|---|---|---|---|---|"]
    lines += ["| " + " | ".join(str(cell).replace("|", "/") for cell in row) + " |" for row in log.entries]
    lines += ["", "## Not loaded, and why", ""] + [f"- {text}" for text in NOT_USED]
    config["cleaning_report"].parent.mkdir(parents=True, exist_ok=True)
    config["cleaning_report"].write_text("\n".join(lines) + "\n", encoding="utf-8")


NOT_USED = [
    "Groundwater level statistics (2 files): the wells use different codes from the well list, so "
    "we cannot tell which are inside the basin.",
    "ESA WorldCover 2020 and 2021: the maker used a different method each year and warns against "
    "comparing them. The built-up maps cover 1975-2020 instead.",
    "Elevation maps (2 files): not a time series. Used for the map and the land-height result.",
    "County population (NDC): whole counties only, so it says nothing about the basin.",
    "Rainfall and temperature index files: lists of download links, not measurements.",
    "Station lists, river lines and district outlines: used for locations, not as measurements.",
]


def add_cleaned_data(config=None):
    """Clean and load everything once. Returns False if it was loaded before."""
    config = config or load_config()
    if not config["database"].is_file():
        raise DatabaseError("Build the research database first (analyst_agent.research_db).")
    conn = connect(config["database"])
    try:
        if conn.execute("SELECT COUNT(*) FROM cleaning_summary").fetchone()[0]:
            return False
        if not conn.execute("SELECT COUNT(*) FROM monthly_discharge").fetchone()[0]:
            raise DatabaseError("Load the river data first (analyst_agent.river_analysis).")
        for name in ("temperature", "groundwater", "census", "floods"):
            verify_fingerprint(config, config[name])
        log, data = CleaningLog(), {}
        log_rain_and_discharge(conn, log)
        data["temperature"] = clean_temperature(config, log)
        data["level"], data["sediment"] = read_river_books(config, log)
        data["groundwater"], data["wells"] = load_groundwater_file(config, log)
        maps = sorted(config["built_up_folder"].glob("GHS_POP_E*.zip"))
        for path in maps:
            verify_fingerprint(config, path)
        data["population_files"] = maps
        data["population"] = [(int(re.search(r"_E(\d{4})_", p.name).group(1)),
                               measure_population(p, config["basin_boundary"])) for p in maps]
        log.summary("Population maps", len(maps), len(maps), len(maps), len(maps), 0, 0)
        data["census"] = clean_census(config, log)
        data["land_use"] = clean_land_use(config, log)
        data["floods"] = clean_floods(config, log)
        with conn:
            save_everything(conn, config, log, data)
        write_outputs(config, log, data)
        return True
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not load the cleaned data: {error}") from error
    finally:
        conn.close()


def main():
    from analyst_agent.more_analysis import refresh_more_results  # avoids a circular import

    config = load_config()
    try:
        loaded = add_cleaned_data(config)
        count = refresh_more_results(config)
    except (DatabaseError, OSError) as error:
        sys.exit(f"Stopped: {error}")
    print("Cleaned data loaded." if loaded else "Cleaned data was already loaded.")
    print(f"{count} results refreshed. Report: {config['cleaning_report']}")


if __name__ == "__main__":
    main()
