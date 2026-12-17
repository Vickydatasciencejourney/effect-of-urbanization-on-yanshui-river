"""Add river discharge and built-up area to the database, then analyse them.

Run after research_db, from the project folder:
    PYTHONPATH=src "../../Downloads/hydrodynamic of wave/river yenshui raw data/research_data/.venv/bin/python" -m analyst_agent.river_analysis

Loading happens once. Running it again only refreshes the calculations.
None of these results prove that one thing causes another.
"""

import calendar
import csv
import math
import re
import sqlite3
import sys

import numpy as np
import pandas as pd

from analyst_agent.built_up import measure_built_up
from analyst_agent.db import DatabaseError, connect
from analyst_agent.research_db import (
    add_source, load_config, read_csv_dicts, save_result, verify_fingerprint,
)
from analyst_agent.yearbook import extract_daily_table

STATION = "1650H006"              # 新市, the only discharge gauge inside the basin
UPSTREAM_AREA_KM2 = 146.46        # printed on every yearbook page
FIRST_YEAR, LAST_YEAR = 2001, 2023
YEARS_WITHOUT_TABLE = {2011}      # the 2011 book has no discharge page for 新市
# Days the yearbook's notes say were affected by a fault, though a value is printed.
DOUBTFUL_DAYS = {"2019-08-13", "2019-09-06", "2020-06-04"}
CREATED_BY = "river_analysis.py"


# --- Statistics -------------------------------------------------------------

def spearman(x, y):
    """Spearman correlation: do two things rise and fall together? (-1 to 1)

    It compares ranks, not sizes, so a few huge floods cannot dominate it.
    """
    return float(np.corrcoef(pd.Series(x).rank(), pd.Series(y).rank())[0, 1])


def mann_kendall(values):
    """Mann-Kendall trend test. Returns the two-sided p-value.

    It counts how often a later value is higher than an earlier one. A small p
    (below 0.05) means such a steady rise or fall is unlikely to be chance.
    """
    v = np.asarray(values, dtype=float)
    n = len(v)
    s = sum(np.sign(v[i + 1:] - v[i]).sum() for i in range(n - 1))
    ties = np.unique(v, return_counts=True)[1]
    variance = (n * (n - 1) * (2 * n + 5) - (ties * (ties - 1) * (2 * ties + 5)).sum()) / 18
    if s == 0 or variance <= 0:
        return 1.0
    z = (abs(s) - 1) / math.sqrt(variance)
    return math.erfc(z / math.sqrt(2))


def sen_slope(times, values):
    """Sen's slope: the middle value of all pairwise slopes (change per year)."""
    t, v = np.asarray(times, dtype=float), np.asarray(values, dtype=float)
    i, j = np.triu_indices(len(v), k=1)
    return float(np.median((v[j] - v[i]) / (t[j] - t[i])))


def describe_trend(by_year):
    """Say in words whether a yearly series has a trend, and how firm that is."""
    def show(p):
        return "p < 0.001" if p < 0.001 else f"p = {p:.3f}" if p < 0.1 else f"p = {p:.2f}"

    p = mann_kendall(by_year)
    text = (f"The trend is statistically significant ({show(p)})." if p < 0.05 else
            f"There is no statistically significant trend ({show(p)}).")
    # A trend can depend on where the record starts, so test a later start too.
    later_start = int(by_year.index.min()) + 10
    later = by_year[by_year.index >= later_start]
    if len(by_year) >= 30:
        later_p = mann_kendall(later)
        text += (f" Starting in {later_start} instead, {show(later_p)}, so the result "
                 + ("holds." if (p < 0.05) == (later_p < 0.05) else
                    "depends on the first ten years. Treat it with caution."))
    return text


# --- Loading ----------------------------------------------------------------

def read_yearbooks(config):
    """Read and check every yearbook. Returns (daily rows, {year: (path, sha256)}, checks)."""
    rows, files, checks = [], {}, 0
    for year in range(FIRST_YEAR, LAST_YEAR + 1):
        path = config["yearbook_folder"] / (
            f"WRA_hydrological_yearbook_{year}_water_level_discharge.pdf")
        sha256 = verify_fingerprint(config, path)
        table, matched = extract_daily_table(path, year)
        if table is None:
            if year not in YEARS_WITHOUT_TABLE:
                raise DatabaseError(f"No discharge table was found for {year}.")
            continue
        if year in YEARS_WITHOUT_TABLE:
            raise DatabaseError(f"{year} has a table after all; update YEARS_WITHOUT_TABLE.")
        files[year] = (path, sha256)
        checks += matched
        for month, day, value, text in table:
            date = f"{year}-{month:02d}-{day:02d}"
            flag = "unchecked" if value is None else "suspect" if date in DOUBTFUL_DAYS else "ok"
            rows.append((date, value, text, flag, year))
    return rows, files, checks


def load_discharge(conn, config, rows, files, checks):
    """Store the daily values and the monthly summary."""
    source_ids = {y: add_source(conn, config, path, sha) for y, (path, sha) in files.items()}
    place = next(r for r in read_csv_dicts(config["grid_points"])
                 if r["dataset"] == "WRA discharge station" and r["station_id"] == STATION)
    conn.execute(
        "INSERT INTO stations (station_id, provider, station_type, name_zh, name_en, river,"
        " basin, lon, lat, twd97_x, twd97_y, in_basin, first_record, last_record, notes)"
        " VALUES (?, 'WRA', 'discharge', '新市', 'Xinshi gauge', '鹽水溪', '鹽水溪',"
        " ?, ?, ?, ?, 1, ?, ?, ?)",
        (STATION, float(place["lon"]), float(place["lat"]), float(place["twd97_x"]),
         float(place["twd97_y"]), rows[0][0], rows[-1][0],
         f"Upstream area {UPSTREAM_AREA_KM2} km2; does not include the lower, urban basin"),
    )
    conn.executemany(
        "INSERT INTO observations (station_id, obs_datetime, param_code, value, value_raw,"
        " resolution, qc_flag, source_id) VALUES (?, ?, 'Q', ?, ?, 'daily', ?, ?)",
        [(STATION, date, value, text, flag, source_ids[year])
         for date, value, text, flag, year in rows],
    )

    by_month = {}
    for date, value, *_ in rows:
        by_month.setdefault((int(date[:4]), int(date[5:7])), []).append(value)
    for (year, month), values in by_month.items():
        good = [v for v in values if v is not None]
        # Same rule as the yearbook: one missing day means no monthly average.
        complete = len(good) == calendar.monthrange(year, month)[1]
        conn.execute(
            "INSERT INTO monthly_discharge VALUES (?, ?, ?, ?, ?, ?, ?)",
            (year, month, "wet" if 5 <= month <= 10 else "dry",
             sum(good) / len(good) if complete else None,
             max(good) if complete else None,
             # m3/s for a day = 86,400 m3; divided by the area gives a depth.
             sum(good) * 86400 / (UPSTREAM_AREA_KM2 * 1e6) * 1000 if complete else None,
             len(good)),
        )
    # A year counts only if all 12 months are complete.
    conn.execute(
        "INSERT INTO yearly_summary (year, mean_flow_m3s)"
        " SELECT year, CASE WHEN COUNT(mean_m3s) = 12 THEN AVG(mean_m3s) END"
        " FROM monthly_discharge WHERE true GROUP BY year"
        " ON CONFLICT (year) DO UPDATE SET mean_flow_m3s = excluded.mean_flow_m3s"
    )
    missing = sum(1 for row in rows if row[1] is None)
    conn.execute(
        "INSERT INTO processing_log (step, table_name, rows_affected, description)"
        " VALUES ('load', 'observations', ?, ?)",
        (len(rows), f"Daily discharge read from {len(files)} yearbook PDFs; {checks} printed "
                    f"10-day and monthly figures matched; {missing} missing days kept as NULL; "
                    f"no table in the book for {sorted(YEARS_WITHOUT_TABLE)}; "
                    f"{len(DOUBTFUL_DAYS)} days flagged suspect from the yearbook's notes."),
    )


def load_built_up(conn, config):
    """Measure and store the built-up area for every GHSL map."""
    paths = sorted(config["built_up_folder"].glob("GHS_BUILT_S_E*.zip"))
    if not paths:
        raise DatabaseError("No built-up maps were found.")
    for path in paths:
        sha256 = verify_fingerprint(config, path)
        built_up, basin = measure_built_up(path, config["basin_boundary"])
        add_source(conn, config, path, sha256)
        year = int(re.search(r"_E(\d{4})_", path.name).group(1))
        conn.execute("INSERT INTO built_up_area VALUES (?, ?, ?)",
                     (year, float(built_up), float(100 * built_up / basin)))


def write_daily_csv(path, rows):
    """Save the extracted daily values as a tidy CSV. Never replaces a file."""
    with open(path, "x", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["station_id", "date", "discharge_m3s", "printed_text", "qc_flag"])
        for date, value, text, flag, _ in rows:
            writer.writerow([STATION, date, "" if value is None else value, text, flag])


# --- Calculations -----------------------------------------------------------

def calculate_river_results(conn):
    """Calculate and store every river and urban-growth result."""
    def table(sql):
        return pd.read_sql_query(sql, conn)

    def sources(pattern):
        return [r[0] for r in conn.execute(
            "SELECT source_id FROM sources WHERE file_name LIKE ? ORDER BY source_id", (pattern,))]

    rain_sources = sources("raw/rainfall/%") + sources("raw/watershed_gis/%")
    book_sources, map_sources = sources("raw/river_discharge/%"), sources("raw/urbanisation/%")
    daily = table("SELECT value FROM observations WHERE param_code = 'Q' AND value IS NOT NULL")["value"]
    flow = table("SELECT year, month, mean_m3s, runoff_mm FROM monthly_discharge"
                 " WHERE mean_m3s IS NOT NULL ORDER BY year, month")
    rain = table("SELECT year, month, rain_mm FROM basin_monthly_rainfall"
                 " WHERE rain_mm IS NOT NULL ORDER BY year, month")
    period = f"{flow['year'].min()}-{flow['year'].max()}"
    gauge_note = ("One gauge (新市) covering 146 km2 upstream. It does not measure the lower, "
                  "more urban part of the basin. There is no 2011 table, and three values in "
                  "2019-2020 are doubtful according to the yearbook. The yearbook also prints "
                  "zero flow for long spells in some years, which still needs checking.")

    save_result(
        conn, key="q_mean", title="Average river discharge at 新市", unit="m3/s",
        value=float(daily.mean()),
        finding=f"Half of all days were below {daily.median():.1f} m3/s. A few floods pull the "
                f"average up; the highest daily value was {daily.max():.0f} m3/s.",
        formula="sum of all daily values / number of days with a value",
        why="A baseline for judging low flows and floods.",
        inputs=f"observations, parameter Q, {period} ({len(daily)} days)",
        limitations=gauge_note, created_by=CREATED_BY, source_ids=book_sources)

    monthly = flow.groupby("month")["mean_m3s"].mean()
    save_result(
        conn, key="q_by_calendar_month", title="Average river discharge for each month of the year",
        unit="m3/s", series={"labels": [int(m) for m in monthly.index],
                             "values": [round(float(v), 2) for v in monthly]},
        finding=f"The peak is in month {int(monthly.idxmax())} and the lowest flow in month "
                f"{int(monthly.idxmin())}.",
        formula="for each calendar month, the mean of the monthly averages",
        why="Shows how strongly the river follows the wet and dry seasons.",
        inputs=f"monthly_discharge.mean_m3s, {period} ({len(flow)} complete months)",
        limitations=gauge_note, created_by=CREATED_BY, source_ids=book_sources)

    # Rainfall and flow together. The season drives both, so each month's usual
    # value is removed first; otherwise we would only rediscover the season.
    both = rain.merge(flow, on=["year", "month"])
    raw_link = spearman(both["rain_mm"], both["mean_m3s"])
    lags, links = [0, 1, 2], []
    rain_by_time = rain.assign(t=rain["year"] * 12 + rain["month"])
    flow_by_time = flow.assign(t=flow["year"] * 12 + flow["month"])
    for lag in lags:
        pairs = flow_by_time.merge(rain_by_time.assign(t=rain_by_time["t"] + lag)[["t", "rain_mm"]], on="t")
        unusual = pairs[["rain_mm", "mean_m3s"]] - pairs.groupby("month")[["rain_mm", "mean_m3s"]].transform("mean")
        links.append(round(spearman(unusual["rain_mm"], unusual["mean_m3s"]), 2))
    save_result(
        conn, key="rain_q_link", title="Link between rainfall and river discharge, by delay in months",
        unit="Spearman correlation", series={"labels": lags, "values": links},
        finding=f"Wetter-than-usual months have higher-than-usual flow in the same month "
                f"({links[0]:.2f}). The link is {links[1]:.2f} one month later and {links[2]:.2f} "
                f"after two. With the season left in, the same-month link is {raw_link:.2f}.",
        formula="Spearman rank correlation of (value - usual value for that calendar month)",
        why="Shows how quickly the river responds to rain.",
        inputs=f"basin_monthly_rainfall and monthly_discharge, {period} ({len(both)} shared months)",
        limitations="Correlation is not proof of cause. Rainfall is for the whole basin, while the "
                    "gauge measures only its upper part. " + gauge_note,
        created_by=CREATED_BY, source_ids=rain_sources + book_sources)

    rain_year = rain.groupby("year")["rain_mm"].agg(["sum", "count"]).query("count == 12")["sum"]
    slope = sen_slope(rain_year.index, rain_year) * 10
    save_result(
        conn, key="rain_trend", title="Change in yearly rainfall", value=slope, unit="mm per decade",
        finding=describe_trend(rain_year),
        formula="Sen's slope x 10, with a Mann-Kendall trend test",
        why="Rainfall change must be ruled out before linking river change to urban growth.",
        inputs=f"basin_monthly_rainfall, {rain_year.index.min()}-{rain_year.index.max()} ({len(rain_year)} years)",
        limitations="The test assumes years are independent. The rainfall grid is interpolated, and "
                    "the number of gauges behind it may have changed over time.",
        created_by=CREATED_BY, source_ids=rain_sources)

    flow_year = flow.groupby("year").agg(q=("mean_m3s", "mean"), runoff=("runoff_mm", "sum"),
                                         n=("month", "count")).query("n == 12")
    slope = sen_slope(flow_year.index, flow_year["q"]) * 10
    save_result(
        conn, key="q_trend", title="Change in yearly river discharge at 新市", value=slope,
        unit="m3/s per decade", finding=describe_trend(flow_year["q"]),
        formula="Sen's slope x 10, with a Mann-Kendall trend test",
        why="Tests whether the river has changed while the basin became more urban.",
        inputs=f"monthly_discharge, {len(flow_year)} complete years in {period}",
        limitations="A short record with missing years, so only a large change could be detected. "
                    + gauge_note, created_by=CREATED_BY, source_ids=book_sources)

    # The five grid points east of the gauge are closest to its upstream area.
    upstream_rain = table(
        "SELECT CAST(substr(obs_datetime,1,4) AS INTEGER) AS year, SUM(value) / COUNT(DISTINCT"
        " o.station_id) AS mm FROM observations o JOIN stations s USING (station_id)"
        " WHERE param_code = 'RAIN' AND s.lon > 120.28 GROUP BY 1").set_index("year")["mm"]
    share = (100 * flow_year["runoff"] / upstream_rain).dropna()
    above = [int(y) for y in share.index[share > 100]]
    save_result(
        conn, key="runoff_share", title="River water as a share of rainfall upstream", unit="%",
        series={"labels": [int(y) for y in share.index], "values": [round(float(v), 1) for v in share]},
        finding=f"Data warning: in {len(above)} of {len(share)} complete years the river carried more "
                "water than the rain that fell upstream. Rain alone cannot explain that, so do not use "
                "this ratio as evidence of urban effects until it is explained.",
        formula="yearly runoff depth (mm) / yearly rainfall (mm) x 100",
        why="Paved land usually raises this share, so it is a key urbanisation measure once the data are sound.",
        inputs="monthly_discharge.runoff_mm; rainfall at grid points east of 120.28E",
        limitations="Possible reasons, not yet checked: irrigation or waste water brought in from outside, "
                    "errors in the flow rating, or rainfall that is too low in the grid. " + gauge_note,
        created_by=CREATED_BY, source_ids=rain_sources + book_sources)

    urban = table("SELECT * FROM built_up_area ORDER BY year")
    first, last = urban.iloc[0], urban.iloc[-1]
    save_result(
        conn, key="built_up", title="Built-up area inside the basin", unit="km2",
        series={"labels": [int(y) for y in urban["year"]],
                "values": [round(float(v), 1) for v in urban["built_up_km2"]]},
        finding=f"It grew from {first['built_up_km2']:.1f} to {last['built_up_km2']:.1f} km2 between "
                f"{int(first['year'])} and {int(last['year'])}, from {first['percent_of_basin']:.1f}% to "
                f"{last['percent_of_basin']:.1f}% of the basin.",
        formula="sum of built-up surface in all 100 m squares whose centre is inside the basin",
        why="The main measure of urbanisation in this project.",
        inputs="built_up_area, GHSL R2023A, every 5 years",
        limitations="Modelled from satellite images, not an official count. It measures buildings, "
                    "not roads or other paved ground.",
        created_by=CREATED_BY, source_ids=map_sources + sources("raw/watershed_gis/%"))


def add_river_data(config=None):
    """Load river and urban data (first time only), then refresh the results.

    Everything is saved together or not at all. Returns a short summary.
    """
    config = config or load_config()
    if not config["database"].is_file():
        raise DatabaseError("Build the research database first (analyst_agent.research_db).")
    conn = connect(config["database"])
    try:
        loaded = conn.execute(
            "SELECT COUNT(*) FROM observations WHERE param_code = 'Q'").fetchone()[0]
        rows = None
        if not loaded:
            rows, files, checks = read_yearbooks(config)
        with conn:
            if rows:
                load_discharge(conn, config, rows, files, checks)
                load_built_up(conn, config)
            calculate_river_results(conn)
        if rows and not config["discharge_csv"].exists():
            write_daily_csv(config["discharge_csv"], rows)
        return {
            "loaded now": bool(rows),
            "days of discharge": conn.execute(
                "SELECT COUNT(value) FROM observations WHERE param_code = 'Q'").fetchone()[0],
            "built-up maps": conn.execute("SELECT COUNT(*) FROM built_up_area").fetchone()[0],
        }
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not add the river data: {error}") from error
    finally:
        conn.close()


def main():
    try:
        summary = add_river_data()
    except (DatabaseError, OSError) as error:
        sys.exit(f"Stopped: {error}")
    for name, value in summary.items():
        print(f"{name}: {value}")


if __name__ == "__main__":
    main()
