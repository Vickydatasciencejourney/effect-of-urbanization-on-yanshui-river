"""Build and read the genuine Yanshui River research database.

What it does, in order:
  1. Checks that the raw files still match their saved SHA-256 fingerprints.
  2. Reads the monthly rainfall file and keeps the grid points inside the basin.
  3. Saves everything in a NEW SQLite file. It refuses to replace an existing one.
  4. Calculates the first results and stores them with their formula and source.

Raw files are only ever read. The practice database (db.py) is separate.

Run from the project folder:
    PYTHONPATH=src python -m analyst_agent.research_db
"""

import csv
import fnmatch
import hashlib
import json
import sqlite3
import sys
import tomllib
from pathlib import Path

import pandas as pd

from analyst_agent.db import PROJECT_ROOT, DatabaseError, connect

CONFIG_PATH = PROJECT_ROOT / "config" / "research.toml"
SCHEMA_PATH = PROJECT_ROOT / "sql" / "yanshui_schema.sql"
GRID_DATASET = "TCCIP 5 km grid point"   # how the station list labels grid points
MISSING_CODES = {"", "NAN"}              # how the rainfall file writes "no value"
RAINFALL_COLUMNS = ["YY", "MM", "WGS84_Lon", "WGS84_Lat", "RainValue"]


def load_config(config_path=CONFIG_PATH):
    """Read research.toml and return full paths plus the dashboard port."""
    with open(config_path, "rb") as file:
        config = tomllib.load(file)
    paths = dict(config["paths"])
    root = paths.pop("research_data")
    local = config_path.with_name("local.toml")      # each person's own folder, not in Git
    if local.is_file():
        with open(local, "rb") as file:
            root = tomllib.load(file)["research_data"]
    root = PROJECT_ROOT / Path(root).expanduser()     # a full path stays as it is
    resolved = {name: root / relative for name, relative in paths.items()}
    resolved["root"] = root
    resolved["port"] = config["dashboard"]["port"]
    resolved["insufficient"] = dict(config.get("insufficient", {}))
    return resolved


def read_csv_dicts(path):
    """Read a small metadata CSV as a list of dictionaries."""
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def sha256_of(path):
    """Return the file's SHA-256 fingerprint."""
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def verify_fingerprint(config, path):
    """Check a raw file against the inventory. Returns the fingerprint."""
    relative = path.relative_to(config["root"]).as_posix()
    saved = {r["file_path"]: r["sha256"] for r in read_csv_dicts(config["inventory"])}
    if relative not in saved:
        raise DatabaseError(f"{relative} is not listed in the dataset inventory.")
    actual = sha256_of(path)
    if actual != saved[relative]:
        raise DatabaseError(
            f"{relative} has changed since it was downloaded: its fingerprint "
            "does not match the inventory. Nothing was loaded."
        )
    return actual


def read_basin_rainfall(config):
    """Read rainfall for the grid points inside the basin.

    Returns (rows, grid_points, rows_in_file). A missing value stays missing
    (None); it is never turned into 0. Original text is kept in value_raw.
    """
    points = [
        p for p in read_csv_dicts(config["grid_points"])
        if p["dataset"] == GRID_DATASET and p["inside_yanshui_basin"] == "True"
    ]
    if not points:
        raise DatabaseError("No rainfall grid points were found inside the basin.")

    # dtype=str: read everything as text first, so no code is silently changed.
    raw = pd.read_csv(
        config["rainfall"], dtype=str, encoding="utf-8-sig", keep_default_na=False
    )
    missing = [c for c in RAINFALL_COLUMNS if c not in raw.columns]
    if missing:
        raise DatabaseError(f"The rainfall file is missing columns: {missing}")

    raw["station_id"] = raw["WGS84_Lon"] + "_" + raw["WGS84_Lat"]
    inside = raw[raw["station_id"].isin({p["station_id"] for p in points})]

    rows = []
    for record in inside.itertuples(index=False):
        text = record.RainValue.strip()
        if text.upper() in MISSING_CODES:
            value, flag = None, "unchecked"
        else:
            try:
                value = float(text)
            except ValueError:
                raise DatabaseError(f"Unreadable rainfall value: {text!r}") from None
            # Rain cannot be negative. Flag it rather than delete it.
            flag = "ok" if value >= 0 else "impossible"
        year, month = int(record.YY), int(record.MM)
        rows.append((record.station_id, year, month, value, record.RainValue, flag))

    found = {row[0] for row in rows}
    absent = sorted({p["station_id"] for p in points} - found)
    if absent:
        raise DatabaseError(f"Grid points missing from the rainfall file: {absent}")
    return rows, points, len(raw)


def add_source(conn, config, path, sha256):
    """Record where a raw file came from. Returns its source_id."""
    relative = path.relative_to(config["root"]).as_posix()
    # One entry can describe many files: "..._YYYY_..." (a year) or "..._E*_...".
    about = next(
        (r for r in read_csv_dicts(config["data_sources"]) if r["local_path"]
         and fnmatch.fnmatchcase(relative, r["local_path"].replace("YYYY", "[12][0-9][0-9][0-9]"))),
        {},
    )
    log = next(
        (r for r in read_csv_dicts(config["download_log"])
         if r["file_path"] == relative and r["result"] == "OK"), {}
    )
    cursor = conn.execute(
        "INSERT INTO sources (file_name, provider, dataset_name, url, accessed_date,"
        " license, sha256, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (relative, about.get("organisation") or "unknown", about.get("dataset"),
         about.get("source_page") or log.get("source_url"),
         (log.get("downloaded_at") or "")[:10] or None,
         about.get("license"), sha256, about.get("notes")),
    )
    return cursor.lastrowid


def save_result(conn, *, key, title, formula, why, inputs, limitations,
                created_by, source_ids, value=None, unit=None, series=None, finding=None):
    """Store one calculation so the dashboard can show it. Returns its ID.

    Use this for every future calculation. Give either `value` (one number) or
    `series` ({"labels": [...], "values": [...]}). Older results are kept.
    """
    if (value is None) == (series is None):
        raise ValueError("Give exactly one of value or series.")
    if series is not None and len(series["labels"]) != len(series["values"]):
        raise ValueError("A series needs the same number of labels and values.")
    if not source_ids:
        raise ValueError("A result must name at least one source.")
    cursor = conn.execute(
        "INSERT INTO analysis_results (result_key, title, value, unit, series_json, finding,"
        " formula, why, inputs, limitations, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (key, title, value, unit, json.dumps(series) if series else None, finding,
         formula, why, inputs, limitations, created_by),
    )
    conn.executemany(
        "INSERT INTO analysis_result_sources VALUES (?, ?)",
        [(cursor.lastrowid, source_id) for source_id in source_ids],
    )
    return cursor.lastrowid


def calculate_rainfall_results(conn, source_ids):
    """Calculate and store the first rainfall results."""
    table = pd.read_sql_query(
        "SELECT year, month, rain_mm FROM basin_monthly_rainfall"
        " WHERE rain_mm IS NOT NULL ORDER BY year, month", conn
    )
    if table.empty:
        raise DatabaseError("There is no basin rainfall to calculate from.")
    first, last = int(table["year"].min()), int(table["year"].max())
    common = {
        "unit": "mm",
        "inputs": f"basin_monthly_rainfall.rain_mm, {first}-{last} ({len(table)} months)",
        "limitations": (
            "Rainfall is a 5 km grid interpolated from gauges, so local storms are "
            "smoothed. The basin average gives every grid point equal weight."
        ),
        "created_by": "research_db.py",
        "source_ids": source_ids,
    }
    save_result(
        conn, key="rain_mean_monthly", title="Average monthly rainfall in the basin",
        value=float(table["rain_mm"].mean()),
        formula="sum of all monthly totals / number of months",
        why="A baseline: later wet and dry periods are compared with it.", **common,
    )

    # Only full years count, otherwise a part-year would look like a dry year.
    by_year = table.groupby("year")["rain_mm"].agg(["sum", "count"])
    full_years = by_year.loc[by_year["count"] == 12, "sum"]
    if not full_years.empty:
        save_result(
            conn, key="rain_mean_annual", title="Average yearly rainfall in the basin",
            value=float(full_years.mean()),
            formula="sum of 12 monthly totals per year, then the mean of all full years",
            why="Shows how much water enters the basin in a typical year.", **common,
        )

    by_month = table.groupby("month")["rain_mm"].mean()
    save_result(
        conn, key="rain_mean_by_calendar_month",
        title="Average rainfall for each month of the year",
        series={"labels": [int(m) for m in by_month.index],
                "values": [round(float(v), 2) for v in by_month]},
        formula="for each calendar month, the mean of that month over all years",
        why="Shows the wet and dry seasons, which drive river flow.", **common,
    )


def _fill_database(conn, config):
    """Load everything into an empty database."""
    fingerprints = {
        name: verify_fingerprint(config, config[name])
        for name in ("rainfall", "basin_shapefile")
    }
    rows, points, rows_in_file = read_basin_rainfall(config)

    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    with conn:  # all-or-nothing save
        rain_source = add_source(conn, config, config["rainfall"], fingerprints["rainfall"])
        basin_source = add_source(
            conn, config, config["basin_shapefile"], fingerprints["basin_shapefile"]
        )
        conn.executemany(
            "INSERT INTO stations (station_id, provider, station_type, name_en, basin,"
            " lon, lat, twd97_x, twd97_y, in_basin, notes)"
            " VALUES (?, 'NSTC TCCIP / NCDR', 'grid_point', ?, '鹽水溪', ?, ?, ?, ?, 1, ?)",
            [(p["station_id"], f"Rainfall grid point {p['lat']}N {p['lon']}E",
              float(p["lon"]), float(p["lat"]), float(p["twd97_x"]), float(p["twd97_y"]),
              p["notes"]) for p in points],
        )
        conn.executemany(
            "INSERT INTO observations (station_id, obs_datetime, param_code, value,"
            " value_raw, resolution, qc_flag, source_id)"
            " VALUES (?, ?, 'RAIN', ?, ?, 'monthly', ?, ?)",
            [(sid, f"{y:04d}-{m:02d}-01", value, text, flag, rain_source)
             for sid, y, m, value, text, flag in rows],
        )
        # A month gets a basin average only if every grid point has a good value.
        conn.execute(
            "INSERT INTO basin_monthly_rainfall (year, month, season, rain_mm, n_points)"
            " SELECT CAST(substr(obs_datetime,1,4) AS INTEGER),"
            "        CAST(substr(obs_datetime,6,2) AS INTEGER),"
            "        CASE WHEN substr(obs_datetime,6,2) BETWEEN '05' AND '10'"
            "             THEN 'wet' ELSE 'dry' END,"
            "        CASE WHEN SUM(qc_flag = 'ok') = ? THEN AVG(value) END,"
            "        SUM(qc_flag = 'ok')"
            " FROM observations WHERE param_code = 'RAIN'"
            " GROUP BY substr(obs_datetime,1,7)", (len(points),)
        )
        conn.execute(
            "INSERT INTO yearly_summary (year, total_rain_mm)"
            " SELECT year, CASE WHEN COUNT(rain_mm) = 12 THEN SUM(rain_mm) END"
            " FROM basin_monthly_rainfall GROUP BY year"
        )
        conn.execute(
            "UPDATE stations SET"
            " first_record = (SELECT MIN(obs_datetime) FROM observations o WHERE o.station_id = stations.station_id),"
            " last_record  = (SELECT MAX(obs_datetime) FROM observations o WHERE o.station_id = stations.station_id)"
        )
        no_value = sum(1 for row in rows if row[3] is None)
        flagged = sum(1 for row in rows if row[5] == "impossible")
        conn.execute(
            "INSERT INTO processing_log (step, table_name, rows_affected, description)"
            " VALUES ('load', 'observations', ?, ?)",
            (len(rows), f"{rows_in_file} rows in the raw file; {rows_in_file - len(rows)} "
                        f"outside the basin were not loaded; {no_value} missing values kept "
                        f"as NULL; {flagged} negative values flagged."),
        )
        calculate_rainfall_results(conn, [rain_source, basin_source])


def build_research_database(config=None):
    """Create the research database. Returns a dictionary of row counts.

    Refuses if the file already exists, so saved results are never lost.
    """
    config = config or load_config()
    db_path = config["database"]
    if db_path.exists():
        raise DatabaseError(f"{db_path} already exists. It was not changed.")

    # Build under a temporary name, so a failure never leaves half a database.
    building = db_path.with_name(db_path.name + ".building")
    building.unlink(missing_ok=True)
    conn = connect(building)
    try:
        _fill_database(conn, config)
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise DatabaseError(f"Broken links between tables: {problems[:3]}")
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("sources", "stations", "observations",
                          "basin_monthly_rainfall", "analysis_results")
        }
        conn.close()
        building.rename(db_path)
        return counts
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not build the research database: {error}") from error
    finally:
        conn.close()
        building.unlink(missing_ok=True)


def main():
    config = load_config()
    try:
        counts = build_research_database(config)
    except (DatabaseError, OSError) as error:
        sys.exit(f"Stopped: {error}")
    print(f"Created {config['database']}")
    for table, count in counts.items():
        print(f"  {table}: {count} rows")


if __name__ == "__main__":
    main()
