"""Prepare the files that other people use: the shared data and the website.

1. data/yanshui/  the cleaned database, the same tables as CSV, and the source lists
2. docs/          the dashboard as plain files, for GitHub Pages

It reads your research folder and never changes it. The large raw files are not
copied; analyst_agent.download_raw fetches them from the official sources. The
raw files in CHANGING are copied, because their sources are updated over time
and would no longer match this study.

    PYTHONPATH=src python -m analyst_agent.publish
"""

import csv
import datetime
import json
import shutil
import sqlite3
import sys

from analyst_agent.dashboard_files import make_file
from analyst_agent.db import PROJECT_ROOT, DatabaseError, connect
from analyst_agent.research_db import load_config

SHARED = PROJECT_ROOT / "data" / "yanshui"
WEBSITE = PROJECT_ROOT / "docs"
COPIES = ["basin_boundary", "map_layers", "map_overlays", "discharge_csv", "inventory", "download_log",
          "data_sources", "grid_points", "district_share", "cleaning_report"]
EXTRA_COPIES = ["metadata/data_dictionary.md", "reports/data_quality_report.md"]
CHANGING = ["raw/*/WRA_*_[0-9]*.csv", "raw/*/NCDR_*.csv"]
# Every table that holds research data. Log tables stay in the database only.
TABLES = ["observations", "stations", "parameters", "sources", "basin_monthly_rainfall",
          "basin_monthly_temperature", "monthly_discharge", "monthly_water_level", "yearly_summary",
          "sediment_samples", "groundwater_quality", "built_up_area", "basin_population",
          "township_urbanisation", "district_population_2020", "land_use", "flood_reports",
          "analysis_results"]
PAGE_FILES = ["index.html", "dashboard.html", "styles.css", "app.js", "story.css", "story.js",
              "scrollcraft.css", "scrollcraft.js", "robots.txt", "sitemap.xml", "og.png", "config.json",
              "data/stations.csv", "data/observations.csv", "data/terrain_grid.json", "data/river_line.json",
              "data/basin_outline.json", "data/basin.json", "data/overlays.json", "data/groundwater.json"]


def share_database(config, target):
    """Copy the database, then keep only the newest, unpaused version of each result."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    source, copy = connect(config["database"], read_only=True), sqlite3.connect(target)
    try:
        source.backup(copy)
        paused = list(config["insufficient"])
        marks = ",".join("?" * len(paused))
        old = (f"SELECT result_id FROM analysis_results WHERE result_key IN ({marks}) OR result_id NOT IN"
               " (SELECT MAX(result_id) FROM analysis_results GROUP BY result_key)")
        copy.execute(f"DELETE FROM analysis_result_sources WHERE result_id IN ({old})", paused)
        copy.execute(f"DELETE FROM analysis_results WHERE result_id IN ({old})", paused)
        copy.commit()
        copy.execute("VACUUM")
    finally:
        source.close()
        copy.close()


def share_tables(database, folder):
    """Write each table as a CSV that Excel, pandas and R can open. Returns {name: rows}."""
    folder.mkdir(parents=True, exist_ok=True)
    conn, counts = connect(database, read_only=True), {}
    try:
        for name in TABLES:
            cursor = conn.execute(f"SELECT * FROM {name}")
            rows = cursor.fetchall()
            with open(folder / f"{name}.csv", "w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file)
                writer.writerow([column[0] for column in cursor.description])
                writer.writerows(rows)                   # a missing value stays an empty cell
            counts[name] = len(rows)
    finally:
        conn.close()
    return counts


def make_website(config, folder, today):
    """Save every file the page reads, so it works without the Python program."""
    for name in PAGE_FILES:
        content, _ = make_file(config, name)
        if name == "config.json":
            page = json.loads(content)
            page["app"]["snapshot"] = f"{today.day} {today:%B %Y}"
            content = json.dumps(page, ensure_ascii=False).encode("utf-8")
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (folder / ".nojekyll").touch()                       # tells GitHub to serve the files as they are


def publish(config=None, shared=SHARED, website=WEBSITE):
    config = config or load_config()
    if config["root"].resolve() == shared.resolve():
        raise DatabaseError("This is already the shared copy. Set your own research folder in config/local.toml.")
    changing = [path for pattern in CHANGING for path in sorted(config["root"].glob(pattern))]
    for path in [config[name] for name in COPIES] + [config["root"] / name for name in EXTRA_COPIES] + changing:
        target = shared / path.relative_to(config["root"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    database = shared / config["database"].relative_to(config["root"])
    share_database(config, database)
    counts = share_tables(database, shared / "tables")
    make_website(config, website, datetime.date.today())
    return counts


def main():
    try:
        counts = publish()
    except (DatabaseError, sqlite3.Error, OSError) as error:
        sys.exit(f"Stopped: {error}")
    for name, rows in counts.items():
        print(f"{name}: {rows:,} rows")


if __name__ == "__main__":
    main()
