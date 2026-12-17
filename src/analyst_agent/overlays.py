"""Prepare the extra layers of the 3D terrain map: sub-basins, townships,
water-level stations and built-up land.

Everything comes from the raw files, which are only read. The result is one
small file, processed/map_overlays.json, that can be rebuilt at any time:
    PYTHONPATH=src "../../Downloads/hydrodynamic of wave/river yenshui raw data/research_data/.venv/bin/python" -m analyst_agent.overlays
"""

import base64
import json
import sys

import numpy as np
import pandas as pd

from analyst_agent.built_up import (
    NO_DATA, built_up_squares, from_mollweide, inside_polygon, read_built_up, to_mollweide,
)
from analyst_agent.clean_datasets import twd97_to_lonlat
from analyst_agent.dashboard_files import TERRAIN_AREA, TERRAIN_STEP
from analyst_agent.db import DatabaseError
from analyst_agent.research_db import load_config, verify_fingerprint
from analyst_agent.terrain import read_shapes, simplify, to_lonlat
from analyst_agent.townships import assign, find_maps, read_townships

BASIN_CODE = "1650"
SUBBASIN_NAMES = {"鹽水溪": "Yanshui River", "鹿耳門溪": "Luermen River"}
SUBBASIN_WITHIN_M = 20       # outlines may be simplified by at most this much
NOT_KNOWN = 255              # marks map points without a satellite value (open sea)


def _basin_ring(config):
    outline = json.loads(config["basin_boundary"].read_text(encoding="utf-8"))
    return [tuple(p) for p in outline["features"][0]["geometry"]["coordinates"][0]]


def _area_km2(points):
    """Area of one closed outline given in metres."""
    x, y = (points - points[0]).T
    return abs(np.dot(x[:-1], y[1:]) - np.dot(x[1:], y[:-1])) / 2e6


def subbasins(config, ring):
    """The official sub-basins that make up the basin, with their names and areas."""
    found = []
    for record, parts in read_shapes(config["subbasins"], "cp950"):
        outline = max(parts, key=_area_km2)
        lon, lat = twd97_to_lonlat(outline[:, 0], outline[:, 1])
        # Neighbours share the border, so test a sample of points INSIDE the sub-basin.
        xs, ys = np.meshgrid(np.linspace(lon.min(), lon.max(), 25), np.linspace(lat.min(), lat.max(), 25))
        own = inside_polygon(xs, ys, list(zip(lon, lat)))
        if inside_polygon(xs[own], ys[own], ring).mean() < 0.9:
            continue
        middle = int(np.hypot(xs[own] - xs[own].mean(), ys[own] - ys[own].mean()).argmin())
        name = record["RV_NAME"]
        found.append({"name": name, "name_en": SUBBASIN_NAMES.get(name, name),
                      "area_km2": round(float(_area_km2(outline)), 1),
                      "label_at": [round(float(xs[own][middle]), 5), round(float(ys[own][middle]), 5)],
                      "outline": to_lonlat(simplify(outline, SUBBASIN_WITHIN_M))})
    if not found:
        raise DatabaseError("No sub-basin was found inside the basin.")
    return found


def township_borders(config):
    """Borders of the townships that reach into the basin, with a point for each name."""
    townships = read_townships(config["districts"])
    _, x, y, _ = built_up_squares(next(iter(find_maps(config, "GHS_BUILT_S_E*.zip").values())),
                                  config["basin_boundary"])
    owner, found = assign(x, y, townships), []
    for number, ((name, english), outlines) in enumerate(townships.items()):
        mine = owner == number
        if not mine.any():
            continue
        # Put the name on the square nearest to the middle, so it is always inside.
        middle = np.hypot(x[mine] - x[mine].mean(), y[mine] - y[mine].mean()).argmin()
        lines = []
        for part in outlines:
            lon, lat = from_mollweide(*simplify(np.array(part), SUBBASIN_WITHIN_M).T)
            lines.append([[round(float(a), 5), round(float(b), 5)] for a, b in zip(lon, lat)])
        at = from_mollweide(x[mine][middle], y[mine][middle])
        found.append({"name": name, "name_en": english, "lines": lines,
                      "label_at": [round(float(v), 5) for v in at]})
    return found


def water_stations(config, ring):
    """(stations, left out). Only stations that lie in the basin AND belong to it.

    A few entries in the official list have the position of a station in our
    basin but the number, river and address of another one.
    """
    table = pd.read_csv(config["water_stations"], dtype=str, encoding="utf-8-sig").fillna("")
    place = table["locationbytwd97_xy"].str.split(expand=True).astype(float)
    table["lon"], table["lat"] = twd97_to_lonlat(place[0].to_numpy(), place[1].to_numpy())
    inside = table[inside_polygon(table["lon"].to_numpy(), table["lat"].to_numpy(), ring)]
    kept, left_out = [], []
    for row in inside.itertuples():
        station = row.basinidentifier
        if not station.startswith(BASIN_CODE):
            left_out.append({"id": station, "name": row.observatoryname, "river": row.rivername,
                             "address": row.locationaddress})
            continue
        kept.append({"id": station, "name": row.observatoryname, "river": row.rivername,
                     "active": row.observationstatus == "現存",
                     "since": int(row.establishdate[:4]) if row.establishdate else None,
                     "alert_1": float(row.alertlevel1) if row.alertlevel1 else None,
                     "alert_2": float(row.alertlevel2) if row.alertlevel2 else None,
                     "lon": round(row.lon, 5), "lat": round(row.lat, 5)})
    return sorted(kept, key=lambda s: (not s["active"], s["id"])), left_out


def built_up_grid(path):
    """Built-up share (0 to 100) around every point of the 3D map, packed as text."""
    west, east, south, north = TERRAIN_AREA
    corners = [to_mollweide(lon, lat) for lon in (west - 0.01, east + 0.01) for lat in (south - 0.01, north + 0.01)]
    cells, box, left, top, size = read_built_up(path, corners)
    x, y = np.meshgrid(left + (np.arange(box[0], box[2]) + 0.5) * size,
                       top - (np.arange(box[1], box[3]) + 0.5) * size)
    lon, lat = from_mollweide(x, y)
    cols, rows = round((east - west) / TERRAIN_STEP) + 1, round((north - south) / TERRAIN_STEP) + 1
    col, row = np.rint((lon - west) / TERRAIN_STEP).astype(int), np.rint((north - lat) / TERRAIN_STEP).astype(int)
    use = (cells != NO_DATA) & (col >= 0) & (col < cols) & (row >= 0) & (row < rows)
    spot = (row * cols + col)[use]
    count = np.bincount(spot, minlength=rows * cols)
    total = np.bincount(spot, weights=cells[use], minlength=rows * cols)
    share = np.full(rows * cols, NOT_KNOWN, dtype="u1")
    share[count > 0] = np.rint(100 * total[count > 0] / count[count > 0] / size**2)
    return base64.b64encode(share.tobytes()).decode("ascii")


def build_overlays(config=None):
    """Write the overlay file. Returns a short summary."""
    config = config or load_config()
    for name in ("subbasins", "districts", "water_stations"):
        verify_fingerprint(config, config[name])
    ring = _basin_ring(config)
    stations, left_out = water_stations(config, ring)
    overlays = {
        "subbasins": subbasins(config, ring), "townships": township_borders(config),
        "water_stations": stations, "water_stations_left_out": left_out,
        "built_up": {str(year): built_up_grid(path)
                     for year, path in find_maps(config, "GHS_BUILT_S_E*.zip").items()},
    }
    config["map_overlays"].write_text(json.dumps(overlays, ensure_ascii=False), encoding="utf-8")
    return {"sub-basins": ", ".join(f"{s['name']} {s['area_km2']} km2" for s in overlays["subbasins"]),
            "townships": len(overlays["townships"]),
            "water-level stations": f"{len(stations)} ({sum(s['active'] for s in stations)} active)",
            "left out, wrong position": ", ".join(s["id"] for s in left_out) or "none",
            "built-up maps": len(overlays["built_up"]),
            "file size KB": config["map_overlays"].stat().st_size // 1024}


def main():
    try:
        summary = build_overlays()
    except (DatabaseError, OSError) as error:
        sys.exit(f"Stopped: {error}")
    for name, value in summary.items():
        print(f"{name}: {value}")


if __name__ == "__main__":
    main()
