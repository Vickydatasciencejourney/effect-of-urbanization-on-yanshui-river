"""Built-up area and population density for the part of each township in the basin.

Every 100 m square of the GHSL maps is given to the township that holds its
centre. Adding up the squares of one township gives its area, its built-up area
and its residents. Only the part INSIDE the basin is counted, so these are not
figures for whole townships.

Run it after clean_datasets. Running it again gives the same table:
    PYTHONPATH=src "../../Downloads/hydrodynamic of wave/river yenshui raw data/research_data/.venv/bin/python" -m analyst_agent.townships
"""

import re
import sqlite3
import sys

import numpy as np

from analyst_agent.built_up import built_up_squares, inside_polygon, population_squares, to_mollweide
from analyst_agent.db import PROJECT_ROOT, DatabaseError, connect
from analyst_agent.research_db import add_source, load_config, save_result, verify_fingerprint
from analyst_agent.terrain import read_shapes

OUTSIDE = ("臺南市以外", "Outside Tainan")   # a few squares on the edge of the basin
TABLE = "township_urbanisation"


def read_townships(path):
    """Tainan's townships as {(Chinese, English name): [outlines in map metres]}."""
    townships = {}
    for record, parts in read_shapes(path, "utf-8", only="TOWN_MOI"):
        if record["COUNTYNAME"] == "臺南市":
            name = (record["TOWNNAME"], record["TOWNENG"].replace(" District", ""))
            townships[name] = [[to_mollweide(lon, lat) for lon, lat in part] for part in parts]
    if not townships:
        raise DatabaseError("No Tainan townships were found in the boundary file.")
    return townships


def assign(x, y, townships):
    """For each square centre, the number of its township in the list, or -1 for none."""
    owner = np.full(x.shape, -1)
    for number, outlines in enumerate(townships.values()):
        inside = np.zeros(x.shape, dtype=bool)
        for ring in outlines:
            xs, ys = zip(*ring)
            near = (x >= min(xs)) & (x <= max(xs)) & (y >= min(ys)) & (y <= max(ys))
            if near.any():
                inside[near] ^= inside_polygon(x[near], y[near], ring)
        if (owner[inside] >= 0).any():
            raise DatabaseError("Two townships overlap in the boundary file.")
        owner[inside] = number
    return owner


def find_maps(config, pattern):
    """{year: map file}, each checked against its recorded fingerprint."""
    found = {int(re.search(r"_E(\d{4})_", p.name).group(1)): p for p in config["built_up_folder"].glob(pattern)}
    for path in found.values():
        verify_fingerprint(config, path)
    return dict(sorted(found.items()))


def measure_townships(config):
    """Rows of (Chinese name, English name, year, area km2, built-up km2, residents)."""
    verify_fingerprint(config, config["districts"])
    townships = read_townships(config["districts"])
    built_maps, people_maps = find_maps(config, "GHS_BUILT_S_E*.zip"), find_maps(config, "GHS_POP_E*.zip")
    if not built_maps or built_maps.keys() != people_maps.keys():
        raise DatabaseError("The built-up and population maps do not cover the same years.")
    names, rows, first = [*townships, OUTSIDE], [], None
    for year in built_maps:
        built, x, y, size = built_up_squares(built_maps[year], config["basin_boundary"])
        people, px, py, _ = population_squares(people_maps[year], config["basin_boundary"])
        if first is None:
            first, owner = (x, y), assign(x, y, townships)
        # All maps must use exactly the same squares, or the figures cannot be combined.
        if not all(np.array_equal(a, b) for a, b in zip((x, y, x, y), (px, py, *first))):
            raise DatabaseError(f"The {year} maps do not line up with the others.")
        for number, name in enumerate(names):
            mine = owner == (number if name != OUTSIDE else -1)
            if mine.any():
                rows.append((*name, year, float(mine.sum() * size * size / 1e6),
                             float(built[mine].sum() / 1e6), float(people[mine].sum())))
    return rows


def check_totals(conn, rows):
    """The townships together must give the basin totals already in the database."""
    for table, value, column in (("built_up_area", "built_up_km2", 4), ("basin_population", "residents", 5)):
        for year, total in conn.execute(f"SELECT year, {value} FROM {table}"):
            mine = sum(row[column] for row in rows if row[2] == year)
            if abs(mine - total) > 1e-6 * total:
                raise DatabaseError(f"{year}: the townships give {mine:,.3f}, but {table} says {total:,.3f}.")


def save_results(conn, rows):
    """Two findings for the dashboard: density of the basin, and the fastest change."""
    def sources(*patterns):
        where = " OR ".join("file_name LIKE ?" for _ in patterns)
        return [r[0] for r in conn.execute(f"SELECT source_id FROM sources WHERE {where}", patterns)]

    years = sorted({row[2] for row in rows})
    first, last = years[0], years[-1]
    density = []
    for year in years:
        part = [row for row in rows if row[2] == year]
        density.append(sum(r[5] for r in part) / sum(r[3] for r in part))
    townships = [row for row in rows if row[0] != OUTSIDE[0]]
    now = {row[:2]: row[5] / row[3] for row in townships if row[2] == last}
    top, low = max(now, key=now.get), min(now, key=now.get)
    common = {"created_by": "townships.py",
              "source_ids": sources("raw/urbanisation/GHS_%", "raw/watershed_gis/%")}
    save_result(
        conn, key="population_density", title="Population density of the basin", unit="people per km2",
        series={"labels": years, "values": [round(v, 1) for v in density]},
        finding=f"On average {density[-1]:,.0f} people per km² in {last}. It is very uneven: about "
                f"{now[top]:,.0f} in {top[1]} {top[0]} but only {now[low]:,.0f} in {low[1]} {low[0]}.",
        formula="residents inside the basin / area inside the basin",
        why="Density shows where people are crowded, which a total cannot.",
        inputs="township_urbanisation, GHSL R2023A, every 5 years",
        limitations="Modelled from satellite images and census totals, not counted. Each township "
                    "counts only its part inside the basin. Areas counted on the map grid are about 0.5% "
                    "larger than the official area, so density is about 0.5% low.", **common)

    grown = {}
    for row in townships:
        if row[2] in (first, last):
            grown[row[:2]] = grown.get(row[:2], 0) + (row[4] if row[2] == last else -row[4])
    order = sorted(grown, key=grown.get, reverse=True)
    save_result(
        conn, key="township_built_up_growth", title="New built-up area by township", unit="km2",
        series={"labels": [f"{en} {zh}" for zh, en in order], "values": [round(grown[n], 2) for n in order]},
        finding=f"Between {first} and {last}, {order[0][1]} {order[0][0]} gained the most built-up area "
                f"({grown[order[0]]:.1f} km²), then {order[1][1]} {order[1][0]} ({grown[order[1]]:.1f} km²).",
        formula=f"built-up area in {last} - built-up area in {first}, inside the basin",
        why="Shows where in the basin the city spread.",
        inputs="township_urbanisation, GHSL R2023A, every 5 years",
        limitations="Buildings only, without roads. Today's township borders are used for every year. "
                    "It does not show any effect on the river.", **common)


def refresh_townships(config=None):
    """Calculate the township table again and save it, all or nothing."""
    config = config or load_config()
    if not config["database"].is_file():
        raise DatabaseError("Build the research database first (analyst_agent.research_db).")
    rows = measure_townships(config)
    schema = (PROJECT_ROOT / "sql" / "yanshui_schema.sql").read_text(encoding="utf-8")
    create = re.search(rf"CREATE TABLE IF NOT EXISTS {TABLE} \(.*?\n\);", schema, re.S).group()
    conn = connect(config["database"])
    try:
        check_totals(conn, rows)
        with conn:
            conn.execute(create)                      # for databases made before this table existed
            conn.execute(f"DELETE FROM {TABLE}")      # only this calculated table
            conn.executemany(f"INSERT INTO {TABLE} VALUES (?, ?, ?, ?, ?, ?)", rows)
            # The township borders are a new source; record them once.
            borders = config["districts"].relative_to(config["root"]).as_posix()
            if not conn.execute("SELECT 1 FROM sources WHERE file_name = ?", (borders,)).fetchone():
                add_source(conn, config, config["districts"], verify_fingerprint(config, config["districts"]))
            save_results(conn, rows)
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not save the township figures: {error}") from error
    finally:
        conn.close()
    return rows


def main():
    try:
        rows = refresh_townships()
    except (DatabaseError, OSError) as error:
        sys.exit(f"Stopped: {error}")
    print(f"Saved {len(rows)} rows for {len({r[0] for r in rows})} areas.")


if __name__ == "__main__":
    main()
