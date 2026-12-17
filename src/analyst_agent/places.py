"""Describe every measuring place: district, height, built-up share and land use.

These fill the station cards on the dashboard. Everything comes from the raw
files; nothing is typed in.
"""

import io
import re
import zipfile

import numpy as np
import pandas as pd
from PIL import Image

from analyst_agent.built_up import inside_polygon, to_mollweide
from analyst_agent.clean_datasets import LAND_CLASSES
from analyst_agent.db import DatabaseError, connect

AROUND_M = 1000              # built-up share is measured within 1 km
# The river runs from east to west, so longitude tells the reach. These limits lie
# halfway between the stations of the first dashboard design. Not an official rule.
UPSTREAM_FROM, MIDSTREAM_FROM = 120.29, 120.22


def reach_of(lon):
    """Upstream (foothills), Midstream (plain) or Downstream (city and coast)."""
    return "Upstream" if lon >= UPSTREAM_FROM else "Midstream" if lon >= MIDSTREAM_FROM else "Downstream"


def list_places(conn):
    """All places with measurements, as (id, kind, name, lon, lat)."""
    places = conn.execute(
        "SELECT station_id, station_type, COALESCE(name_zh, ''), lon, lat FROM stations"
        " WHERE station_type IN ('grid_point', 'discharge') ORDER BY station_type, lon DESC, lat DESC").fetchall()
    # Wells of different depth at one site are shown as one place.
    places += conn.execute(
        "SELECT g.site, 'groundwater', g.site, AVG(s.lon), AVG(s.lat)"
        " FROM (SELECT DISTINCT site, well_id FROM groundwater_quality) g"
        " JOIN stations s ON s.station_id = g.well_id GROUP BY g.site ORDER BY 4 DESC").fetchall()
    return places


def built_up_around(config, spots):
    """Built-up share (%) within 1 km of each (lon, lat), from the 2020 map."""
    path = next(iter(config["built_up_folder"].glob("GHS_BUILT_S_E2020*.zip")), None)
    if path is None:
        raise DatabaseError("The 2020 built-up map was not found.")
    with zipfile.ZipFile(path) as archive:
        data = archive.read(next(n for n in archive.namelist() if n.endswith(".tif")))
    limit, Image.MAX_IMAGE_PIXELS = Image.MAX_IMAGE_PIXELS, None
    try:
        with Image.open(io.BytesIO(data)) as image:
            size = image.tag_v2[33550][0]
            left, top = image.tag_v2[33922][3:5]
            cells = np.asarray(image)
    finally:
        Image.MAX_IMAGE_PIXELS = limit
    reach, shares = int(AROUND_M // size) + 1, []
    for lon, lat in spots:
        x, y = to_mollweide(lon, lat)
        col, row = int((x - left) // size), int((top - y) // size)
        rows, cols = np.mgrid[row - reach:row + reach + 1, col - reach:col + reach + 1]
        near = np.hypot(left + (cols + 0.5) * size - x, top - (rows + 0.5) * size - y) <= AROUND_M
        values = cells[rows[near], cols[near]].astype(float)
        values = values[values <= size * size]  # leaves out "no data" (open sea)
        shares.append(round(100 * values.mean() / (size * size)) if values.size else None)
    return shares


def district_land_use(config):
    """The two largest land uses in each Tainan district, from the newest survey."""
    path = sorted(config["land_use_folder"].glob("NLSC_landuse_stats_township_*.csv"),
                  key=lambda p: re.search(r"township_(\d{4})", p.name).group(1))[-1]
    raw = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    county, district = raw.columns[:2]
    areas = raw[raw[county].isin(["臺南市", "台南市"])].set_index(district)[raw.columns[3:]].astype(float)
    codes = [re.search(r"\d{2}", c).group() for c in areas.columns]
    grouped = areas.T.groupby(codes).sum().T.rename(columns=LAND_CLASSES)
    share = 100 * grouped.div(grouped.sum(axis=1), axis=0)
    return {name: " and ".join(f"{use} {value:.0f}%" for use, value in row.nlargest(2).items()).capitalize()
            for name, row in share.iterrows()}


def describe_places(config, grid):
    """Return {place id: details} for the dashboard's station cards."""
    from analyst_agent.terrain import height_at, read_shapes  # avoids a circular import

    conn = connect(config["database"], read_only=True)
    try:
        places = list_places(conn)
    finally:
        conn.close()
    districts = [(r, parts) for r, parts in read_shapes(config["districts"], "utf-8", only="TOWN_MOI")
                 if r["COUNTYNAME"] == "臺南市"]
    land_use = district_land_use(config)
    shares = built_up_around(config, [(lon, lat) for *_, lon, lat in places])

    details, counters = {}, {}
    prefixes = {"grid_point": "RG", "groundwater": "GW"}
    for (place, kind, name, lon, lat), built_up in zip(places, shares):
        here = next((r for r, parts in districts
                     if sum(inside_polygon(np.array([lon]), np.array([lat]), [tuple(p) for p in part])[0]
                            for part in parts) % 2), None)
        english = here["TOWNENG"].replace(" District", "") if here else "Offshore"
        height = round(height_at(grid, lon, lat))
        counters[kind] = counters.get(kind, 0) + 1
        details[place] = {
            "code": f"{prefixes[kind]}-{counters[kind]:02d}" if kind in prefixes else place,
            "name": {"grid_point": f"{english} grid point", "discharge": f"{name} river gauge",
                     "groundwater": f"{name} wells"}[kind],
            "district": f"{english} {here['TOWNNAME']}" if here else "Outside Tainan's districts",
            "land_use": land_use.get(here["TOWNNAME"], "Not known") if here else "Not known",
            "elevation_m": height, "reach": reach_of(lon), "built_up_pct": built_up,
            "lon": lon, "lat": lat,
        }
    return details
