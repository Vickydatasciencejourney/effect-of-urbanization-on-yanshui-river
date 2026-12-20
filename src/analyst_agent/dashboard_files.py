"""Make the data files that the dashboard page reads, straight from the database.

The page design expects config.json and a data/ folder. Nothing is stored twice:
each file below is produced from the research database when the page asks.
"""

import base64
import csv
import io
import json
import sqlite3
import sys

import numpy as np

from analyst_agent.db import PROJECT_ROOT, DatabaseError, connect

PAGE_FOLDER = PROJECT_ROOT / "dashboard"
GROUNDWATER = {"ammonia": "GW_AMMONIA", "arsenic": "GW_ARSENIC", "nitrate": "GW_NITRATE",
               "ph": "GW_PH", "conductivity": "GW_CONDUCTIVITY"}
TERRAIN_STEP = 0.002                                  # degrees, about 200 m
TERRAIN_AREA = (120.06, 120.46, 22.88, 23.18)         # west, east, south, north
# Files of the website that are served exactly as they are saved in the dashboard folder.
# index.html is the story page; dashboard.html is the dashboard itself.
STATIC_FILES = ("index.html", "dashboard.html", "styles.css", "app.js", "story.css", "story.js",
                "scrollcraft.css", "scrollcraft.js", "robots.txt", "sitemap.xml", "og.png")
STATIC_KINDS = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8",
                "js": "text/javascript; charset=utf-8", "txt": "text/plain; charset=utf-8",
                "xml": "application/xml; charset=utf-8", "png": "image/png"}


def _csv(headings, rows):
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(headings)
    writer.writerows(rows)
    return text.getvalue()


def _layers(config):
    """The prepared map file (elevation, rivers, station details)."""
    if not config["map_layers"].is_file():
        raise DatabaseError("The map file is missing. Build it with: "
                            f'PYTHONPATH=src "{sys.executable}" -m analyst_agent.terrain')
    return json.loads(config["map_layers"].read_text(encoding="utf-8"))


def stations_csv(config):
    """One row per measuring place, with real district, height and built-up share."""
    rows = []
    for key, p in _layers(config)["places"].items():
        rows.append([p["code"], p["name"], p["reach"], p["district"], p["lat"], p["lon"], p["elevation_m"],
                     p["land_use"], "" if p["built_up_pct"] is None else p["built_up_pct"], "yes", 0])
    return _csv(["station_id", "station_name", "reach", "district", "lat", "lon", "elevation_m", "land_use",
                 "built_up_pct", "in_basin", "is_placeholder"], rows)


def observations_csv(conn, config):
    """Every cleaned record. Doubtful values keep their flag; missing ones are left out."""
    code = {key: p["code"] for key, p in _layers(config)["places"].items()}
    gauge = conn.execute("SELECT station_id FROM stations WHERE station_type = 'discharge'").fetchone()
    gauge = code.get(gauge[0], gauge[0]) if gauge else ""
    rows = []

    def add(sql, param, unit, station=None):
        for place, date, value, flag, raw in conn.execute(sql):
            rows.append([station or code.get(place, place), f"{date}T00:00:00+08:00", param,
                         round(value, 4), unit, flag, 0, raw])

    monthly = ("SELECT station_id, obs_datetime, value, qc_flag, value_raw FROM observations"
               " WHERE param_code = '{}' AND value IS NOT NULL ORDER BY obs_datetime, station_id")
    add(monthly.format("RAIN"), "RAIN", "mm")
    add(monthly.format("AT"), "TEMP", "°C")
    add("SELECT '', printf('%d-%02d-01', year, month), mean_m3s, 'ok', '' FROM monthly_discharge"
        " WHERE mean_m3s IS NOT NULL ORDER BY year, month", "FLOW", "m³/s", gauge)
    add("SELECT '', sample_date, suspended_mg_l, qc_flag, suspended_mg_l FROM sediment_samples"
        " ORDER BY sample_date", "SS", "mg/L", gauge)
    for substance, param in GROUNDWATER.items():
        unit = {"GW_PH": "", "GW_CONDUCTIVITY": "µS/cm"}.get(param, "mg/L")
        add("SELECT site, sample_date, value, qc_flag, value_raw FROM groundwater_quality WHERE substance ="
            f" '{substance}' AND value IS NOT NULL ORDER BY sample_date, well_id", param, unit)
    # Figures for the whole basin are used by the coverage table, not by a station.
    for param, table, value, unit in (("BUILT", "built_up_area", "built_up_km2", "km2"),
                                      ("PEOPLE", "basin_population", "residents", "people"),
                                      ("FLOOD", "flood_reports", "SUM(places)", "places")):
        add(f"SELECT '', year || '-01-01', {value}, 'ok', '' FROM {table} GROUP BY year ORDER BY year",
            param, unit, "BASIN")
    return _csv(["station_id", "obs_datetime", "param_code", "value", "unit", "qc_flag", "censored",
                 "value_raw"], rows)


def terrain_grid(config):
    """Real heights in the layout of the design (rows run north to south)."""
    t = _layers(config)["terrain"]
    heights = np.frombuffer(base64.b64decode(t["decimetres"]), "<i2").reshape(t["rows"], t["cols"]) / 10
    west, east, south, north = TERRAIN_AREA
    lon = t["west"] + (np.arange(t["cols"]) + 0.5) * (t["east"] - t["west"]) / t["cols"]
    lat = t["north"] - (np.arange(t["rows"]) + 0.5) * (t["north"] - t["south"]) / t["rows"]
    columns = np.arange(round((east - west) / TERRAIN_STEP) + 1) * TERRAIN_STEP + west
    lines = north - np.arange(round((north - south) / TERRAIN_STEP) + 1) * TERRAIN_STEP
    # Each grid point is the average of the squares around it.
    near_x = [np.abs(lon - x) <= TERRAIN_STEP / 2 for x in columns]
    near_y = [np.abs(lat - y) <= TERRAIN_STEP / 2 for y in lines]
    z = [round(float(heights[np.ix_(row, col)].mean()), 1) for row in near_y for col in near_x]
    return {"meta": {"status": "real", "note": "Copernicus GLO-30, averaged", "crs": "EPSG:4326", "unit": "m"},
            "lng0": west, "lat0": north, "dlng": TERRAIN_STEP, "dlat": TERRAIN_STEP,
            "ncols": len(columns), "nrows": len(lines), "z": z}


def _results(conn, config):
    """The newest version of every saved calculation, without paused conclusions."""
    names = ("result_key", "title", "value", "unit", "series_json", "finding", "formula", "limitations")
    rows = conn.execute(f"SELECT {', '.join(names)} FROM analysis_results WHERE result_id IN"
                        " (SELECT MAX(result_id) FROM analysis_results GROUP BY result_key)").fetchall()
    results = {}
    for row in rows:
        result = dict(zip(names, row))
        series = result.pop("series_json")
        result["series"] = json.loads(series) if series else None
        reason = config["insufficient"].get(result["result_key"])
        if reason:
            result.update(value=None, series=None, finding=None, insufficient=reason)
        results[result.pop("result_key")] = result
    return results


def _townships(conn):
    """Township figures, or an empty list if townships.py has not been run yet."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'township_urbanisation'").fetchone():
        return []
    return conn.execute("SELECT district, district_en, year, area_km2, built_up_km2, residents"
                        " FROM township_urbanisation ORDER BY district, year").fetchall()


def basin_json(conn, config):
    """Basin-wide series and the saved results."""
    def table(sql):
        return conn.execute(sql).fetchall()

    return {
        "results": _results(conn, config),
        "built_up": table("SELECT year, built_up_km2, percent_of_basin FROM built_up_area ORDER BY year"),
        "people": table("SELECT year, residents FROM basin_population ORDER BY year"),
        "townships": _townships(conn),
        "land_use": table("SELECT survey, class_name, percent_of_basin FROM land_use ORDER BY survey, class_name"),
        "floods": table("SELECT year, source, places FROM flood_reports ORDER BY year, source"),
        "rain": table("SELECT year, month, rain_mm FROM basin_monthly_rainfall WHERE rain_mm IS NOT NULL"
                      " ORDER BY year, month"),
        "cleaning": table("SELECT dataset, rows_raw, rows_used, usable, missing, flagged FROM cleaning_summary"),
        "sources": table("SELECT source_id, dataset_name, provider, accessed_date, license, COUNT(*)"
                         " FROM sources GROUP BY dataset_name, provider ORDER BY source_id"),
    }


EARLY, LATE = (1999, 2010), (2016, 2025)               # the two periods the story page compares


def groundwater_json(conn):
    """Groundwater for the story page: the same wells early and late, and the yearly trap.

    A yearly median mixes whichever wells were sampled that year. Later years sampled fewer,
    mostly coastal wells, so the median jumps although single wells hardly changed. The page
    shows both, which is why it gets them side by side.
    """
    def median(values):
        return float(np.median(values)) if values else None

    rows = conn.execute("SELECT well_id, site, well_depth_m, CAST(substr(sample_date, 1, 4) AS INTEGER), substance,"
                        " value FROM groundwater_quality WHERE qc_flag = 'ok' AND value IS NOT NULL"
                        " AND substance IN ('ammonia', 'chloride') ORDER BY well_id").fetchall()
    wells, yearly = {}, {}
    for well, site, depth, year, substance, value in rows:
        entry = wells.setdefault((substance, well), {"well": well, "site": site, "depth_m": depth,
                                                      "early": [], "late": [], "years": []})
        entry["years"].append(year)
        for name, (first, last) in (("early", EARLY), ("late", LATE)):
            if first <= year <= last:
                entry[name].append(value)
        if substance == "chloride":
            yearly.setdefault(year, {}).setdefault(well, []).append(value)
    out = {"periods": {"early": list(EARLY), "late": list(LATE)}, "ammonia": [], "chloride": [],
           "chloride_by_year": []}
    for (substance, _), entry in sorted(wells.items(), key=lambda item: (item[0][0], item[1]["site"], item[1]["well"])):
        if entry["early"] and entry["late"]:
            out[substance].append({"well": entry["well"], "site": entry["site"], "depth_m": entry["depth_m"],
                                   "early": median(entry["early"]), "late": median(entry["late"]),
                                   "first_year": min(entry["years"]), "last_year": max(entry["years"])})
    for year in sorted(yearly):
        per_well = [median(values) for values in yearly[year].values()]
        out["chloride_by_year"].append({"year": year, "median": median(per_well), "wells": len(per_well)})
    return out


def page_config(conn, config):
    """The design's config.json, with the basin facts filled in from the database."""
    page = json.loads((PAGE_FOLDER / "config.json").read_text(encoding="utf-8"))
    results = _results(conn, config)
    area = json.loads(config["basin_boundary"].read_text(encoding="utf-8"))["features"][0]["properties"]["area_km2"]
    facts = [{"label": "Drainage area", "value": f"{area:.1f} km²", "note": "Official WRA basin outline."}]
    for key, label, text in (("rain_mean_annual", "Average yearly rainfall", "{:,.0f} mm"),
                             ("q_mean", "Average discharge at 新市", "{:.1f} m³/s")):
        if results.get(key, {}).get("value") is not None:
            facts.append({"label": label, "value": text.format(results[key]["value"]),
                          "note": results[key]["finding"] or "Mean of all full years, 1960 to 2024."})
    if results.get("elevation", {}).get("finding"):
        facts.append({"label": "Land height", "value": f"{results['elevation']['series']['values'][0]:.0f}% below 5 m",
                      "note": results["elevation"]["finding"]})
    page["facts"] = facts
    return page


def make_file(config, name):
    """Return (content, content type) for one file the page asks for, or None."""
    if name in STATIC_FILES:
        kind = STATIC_KINDS[name.rsplit(".")[-1]]
        return (PAGE_FOLDER / name).read_bytes(), kind
    if name == "data/stations.csv":
        return stations_csv(config).encode("utf-8"), "text/csv; charset=utf-8"
    if name == "data/overlays.json":
        # Not built yet: the page then says so instead of failing.
        ready = config["map_overlays"].is_file()
        return config["map_overlays"].read_bytes() if ready else b"{}", "application/json; charset=utf-8"
    if name == "data/basin_outline.json":
        return config["basin_boundary"].read_bytes(), "application/json; charset=utf-8"
    makers = {"data/terrain_grid.json": lambda conn: terrain_grid(config),
              "data/river_line.json": lambda conn: _layers(config)["rivers"],
              "data/basin.json": lambda conn: basin_json(conn, config),
              "data/groundwater.json": lambda conn: groundwater_json(conn),
              "config.json": lambda conn: page_config(conn, config)}
    if name not in makers and name != "data/observations.csv":
        return None
    conn = connect(config["database"], read_only=True)
    try:
        if name == "data/observations.csv":
            return observations_csv(conn, config).encode("utf-8"), "text/csv; charset=utf-8"
        return (json.dumps(makers[name](conn), ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8")
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not read the research database: {error}") from error
    finally:
        conn.close()
