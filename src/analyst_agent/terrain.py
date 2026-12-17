"""Prepare real elevation and real river lines for the dashboard map.

Elevation: Copernicus GLO-30, one height every 30 m. We average blocks of 3 x 3
into squares of about 90 m, which is light enough for a web page. It measures
the SURFACE, so buildings and trees make a city look a few metres too high.

Rivers: the official Water Resources Agency (WRA) files.

Run from the project folder:
    PYTHONPATH=src "../../Downloads/hydrodynamic of wave/river yenshui raw data/research_data/.venv/bin/python" -m analyst_agent.terrain
"""

import base64
import json
import sqlite3
import struct
import sys
import zipfile

import numpy as np
import pandas as pd
from PIL import Image

from analyst_agent.built_up import inside_polygon
from analyst_agent.clean_datasets import twd97_to_lonlat
from analyst_agent.db import DatabaseError, connect
from analyst_agent.places import describe_places
from analyst_agent.research_db import add_source, load_config, save_result, verify_fingerprint

# The map area, in degrees. It covers the whole basin with a margin.
WEST, EAST, SOUTH, NORTH = 120.0, 120.5, 22.85, 23.2
CELLS_PER_DEGREE = 3600     # the source has one height every 1/3600 degree
BLOCK = 3                   # average 3 x 3 heights into one
RIVER_NAME = "鹽水溪"
LOW_LAND_M = 5
KEEP_WITHIN_M = 8           # river lines may be simplified by at most this much


# --- Elevation --------------------------------------------------------------

def read_tile(path, south):
    """Read one 1 x 1 degree elevation tile and check that it is the right one."""
    with Image.open(path) as image:
        tie, size = image.tag_v2[33922], image.tag_v2[33550]
        expected = (CELLS_PER_DEGREE, CELLS_PER_DEGREE)
        if image.size != expected or (round(tie[3]), round(tie[4])) != (120, south + 1) \
                or abs(size[0] * CELLS_PER_DEGREE - 1) > 1e-6:
            raise DatabaseError(f"{path.name} does not cover the expected area.")
        heights = np.asarray(image, dtype=np.float64)
    if not np.isfinite(heights).all() or heights.min() < -100 or heights.max() > 4000:
        raise DatabaseError(f"{path.name} holds impossible heights for Taiwan.")
    return heights


def build_grid(north_tile, south_tile):
    """Join two tiles, cut out the map area and average it. Rows run north to south."""
    both = np.vstack([north_tile, south_tile])  # covers 24 N down to 22 N
    top, bottom = round((24 - NORTH) * CELLS_PER_DEGREE), round((24 - SOUTH) * CELLS_PER_DEGREE)
    left, right = round((WEST - 120) * CELLS_PER_DEGREE), round((EAST - 120) * CELLS_PER_DEGREE)
    area = both[top:bottom, left:right]
    rows, cols = area.shape[0] // BLOCK, area.shape[1] // BLOCK
    return area.reshape(rows, BLOCK, cols, BLOCK).mean(axis=(1, 3))


def cell_centres(grid):
    """Longitude and latitude of the middle of every square."""
    rows, cols = grid.shape
    lon = WEST + (np.arange(cols) + 0.5) * (EAST - WEST) / cols
    lat = NORTH - (np.arange(rows) + 0.5) * (NORTH - SOUTH) / rows
    return np.meshgrid(lon, lat)


def height_at(grid, lon, lat):
    """Height at one place, blended from the four nearest squares."""
    rows, cols = grid.shape
    x = np.clip((lon - WEST) / (EAST - WEST) * cols - 0.5, 0, cols - 1.001)
    y = np.clip((NORTH - lat) / (NORTH - SOUTH) * rows - 0.5, 0, rows - 1.001)
    i, j = int(y), int(x)
    a, b = y - i, x - j
    return float(grid[i, j] * (1 - a) * (1 - b) + grid[i, j + 1] * (1 - a) * b
                 + grid[i + 1, j] * a * (1 - b) + grid[i + 1, j + 1] * a * b)


# --- Rivers -----------------------------------------------------------------

def read_shapes(zip_path, encoding, only=""):
    """Read a zipped shapefile. Returns a list of (fields, [arrays of x, y]).

    `only` picks one shapefile by name when the zip holds several.
    """
    with zipfile.ZipFile(zip_path) as archive:
        names = {n.rsplit(".", 1)[-1].lower(): n for n in archive.namelist()
                 if n.endswith((".shp", ".dbf")) and only in n}
        shp, dbf = archive.read(names["shp"]), archive.read(names["dbf"])

    count, header, length = struct.unpack("<IHH", dbf[4:12])
    fields, at = [], 32
    while dbf[at] != 0x0D:
        fields.append((dbf[at:at + 11].split(b"\0")[0].decode("ascii"), dbf[at + 16]))
        at += 32
    records = []
    for i in range(count):
        place, record = header + i * length + 1, {}
        for name, width in fields:
            record[name] = dbf[place:place + width].decode(encoding, "replace").strip()
            place += width
        records.append(record)

    shapes, at = [], 100
    while at < len(shp):
        size = struct.unpack(">i", shp[at + 4:at + 8])[0] * 2
        body = shp[at + 8:at + 8 + size]
        at += 8 + size
        if struct.unpack("<i", body[:4])[0] not in (3, 5):  # 3 = line, 5 = area
            shapes.append([])
            continue
        parts, points = struct.unpack("<ii", body[36:44])
        starts = [*struct.unpack(f"<{parts}i", body[44:44 + 4 * parts]), points]
        xy = np.frombuffer(body, "<f8", 2 * points, 44 + 4 * parts).reshape(-1, 2)
        shapes.append([xy[a:b] for a, b in zip(starts, starts[1:])])
    if len(shapes) != len(records):
        raise DatabaseError(f"{zip_path.name}: shapes and names do not match up.")
    return list(zip(records, shapes))


def simplify(points, tolerance=KEEP_WITHIN_M):
    """Drop points that change a line by less than the tolerance (Douglas-Peucker)."""
    keep = np.zeros(len(points), dtype=bool)
    keep[[0, -1]] = True
    todo = [(0, len(points) - 1)]
    while todo:
        first, last = todo.pop()
        if last - first < 2:
            continue
        start, along = points[first], points[last] - points[first]
        between = points[first + 1:last] - start
        length2 = (along**2).sum()
        share = np.clip(between @ along / length2, 0, 1) if length2 else np.zeros(len(between))
        away = np.hypot(*(between - share[:, None] * along).T)
        if away.max() > tolerance:
            middle = first + 1 + int(away.argmax())
            keep[middle] = True
            todo += [(first, middle), (middle, last)]
    return points[keep]


def to_lonlat(points):
    lon, lat = twd97_to_lonlat(points[:, 0], points[:, 1])
    return [[round(float(a), 5), round(float(b), 5)] for a, b in zip(lon, lat)]


def basin_rivers(config, ring):
    """River channels and streams inside the basin, as GeoJSON features.

    A stream called 鹽水溪 also exists outside this basin, so we select by place,
    never by name alone.
    """
    box = np.array(ring)

    def in_basin(points):
        lon, lat = twd97_to_lonlat(points[:, 0], points[:, 1])
        if lon.max() < box[:, 0].min() or lon.min() > box[:, 0].max() \
                or lat.max() < box[:, 1].min() or lat.min() > box[:, 1].max():
            return False
        return inside_polygon(lon, lat, ring).mean() > 0.5

    features = []
    for record, parts in read_shapes(config["river_channels"], "utf-8"):
        if record["RIVER_NAME"] != RIVER_NAME:
            continue
        for part in parts:
            outline = simplify(part)
            if len(outline) >= 4 and in_basin(part):
                features.append({"type": "Feature", "properties": {"kind": "main"},
                                 "geometry": {"type": "Polygon", "coordinates": [to_lonlat(outline)]}})
    for record, parts in read_shapes(config["river_lines"], "cp950"):
        for part in parts:
            if len(part) >= 2 and in_basin(part):
                kind = "main" if record["NAME"] == RIVER_NAME else "stream"
                features.append({"type": "Feature", "properties": {"kind": kind, "name": record["NAME"]},
                                 "geometry": {"type": "LineString", "coordinates": to_lonlat(simplify(part))}})
    if not any(f["properties"]["kind"] == "main" for f in features):
        raise DatabaseError("The main Yanshui River was not found in the river files.")
    return features


# --- Checking and saving ----------------------------------------------------

def compare_with_wells(config, grid, ring):
    """Compare our heights with the surveyed ground height of wells in the basin."""
    wells = pd.read_csv(config["wells"], dtype=str, encoding="utf-8-sig")
    rows = []
    for place, ground in zip(wells["locationbytwd97"], wells["groundheight"]):
        parts = str(place).split()
        try:
            x, y, height = float(parts[0]), float(parts[1]), float(ground)
        except (ValueError, IndexError):
            continue
        if height == 0:
            continue  # the well list uses 0.0 where no height was surveyed
        lon, lat = twd97_to_lonlat(np.array([x]), np.array([y]))
        if inside_polygon(lon, lat, ring)[0]:
            # Wells of one site stand side by side, so count each 100 m spot once.
            rows.append((round(x, -2), round(y, -2), height, height_at(grid, lon[0], lat[0])))
    return pd.DataFrame(rows, columns=["x", "y", "surveyed", "ours"]).drop_duplicates(["x", "y"])


def build_map_layers(config=None):
    """Create the map file and store the elevation result. Returns a summary."""
    config = config or load_config()
    tiles = [config["elevation_folder"] / f"Copernicus_DSM_COG_10_N{n}_00_E120_00_DEM.tif" for n in (23, 22)]
    files = [*tiles, config["river_channels"], config["river_lines"], config["wells"]]
    fingerprints = {path: verify_fingerprint(config, path) for path in files}

    grid = build_grid(read_tile(tiles[0], 23), read_tile(tiles[1], 22))
    outline = json.loads(config["basin_boundary"].read_text(encoding="utf-8"))
    ring = [tuple(p) for p in outline["features"][0]["geometry"]["coordinates"][0]]
    rivers = basin_rivers(config, ring)
    in_basin = grid[inside_polygon(*cell_centres(grid), ring)]
    wells = compare_with_wells(config, grid, ring)
    if len(wells) < 5:
        raise DatabaseError("Too few surveyed wells to check the heights.")
    gap = wells["ours"] - wells["surveyed"]

    # Heights travel as whole decimetres (0.1 m) in two bytes each, packed as text.
    packed = np.round(grid * 10).astype("<i2").tobytes()
    layers = {
        "terrain": {"west": WEST, "east": EAST, "south": SOUTH, "north": NORTH,
                    "rows": grid.shape[0], "cols": grid.shape[1],
                    "decimetres": base64.b64encode(packed).decode("ascii")},
        "rivers": {"type": "FeatureCollection", "features": rivers},
        "places": describe_places(config, grid),
    }
    config["map_layers"].write_text(json.dumps(layers, ensure_ascii=False), encoding="utf-8")

    edges = [-100, LOW_LAND_M, 10, 20, 50, 100, 10000]
    labels = ["below 5 m", "5-10 m", "10-20 m", "20-50 m", "50-100 m", "above 100 m"]
    shares = 100 * np.histogram(in_basin, bins=edges)[0] / in_basin.size
    conn = connect(config["database"])
    try:
        with conn:
            ids = []
            for path, sha256 in fingerprints.items():
                name = path.relative_to(config["root"]).as_posix()
                found = conn.execute("SELECT source_id FROM sources WHERE file_name = ?", (name,)).fetchone()
                ids.append(found[0] if found else add_source(conn, config, path, sha256))
            save_result(
                conn, key="elevation", title="Height of the land in the basin", unit="% of basin",
                series={"labels": labels, "values": [round(float(s), 1) for s in shares]},
                finding=f"{shares[0]:.0f}% of the basin is below {LOW_LAND_M} m, and half of it is below "
                        f"{np.median(in_basin):.0f} m. The highest 90 m square is {in_basin.max():.0f} m.",
                formula="share of 90 m squares inside the basin in each height range",
                why="Low, flat land drains slowly, so it floods more easily.",
                inputs=f"Copernicus GLO-30 elevation, {in_basin.size:,} squares",
                limitations="This is the height of the surface, including buildings and trees. At "
                            f"{len(wells)} surveyed well sites our heights were typically "
                            f"{abs(gap.median()):.1f} m too {'high' if gap.median() > 0 else 'low'}, so the true "
                            "share of low land is probably larger. Do not use these heights for flood depths.",
                created_by="terrain.py", source_ids=sorted(set(ids)))
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not save the elevation result: {error}") from error
    finally:
        conn.close()
    return {"squares in basin": int(in_basin.size), "river shapes": len(rivers), "wells compared": len(wells),
            "middle difference m": round(float(gap.median()), 2),
            "middle size of difference m": round(float(gap.abs().median()), 2),
            "largest difference m": round(float(gap.abs().max()), 1),
            "file size KB": config["map_layers"].stat().st_size // 1024}


def main():
    try:
        summary = build_map_layers()
    except (DatabaseError, OSError) as error:
        sys.exit(f"Stopped: {error}")
    for name, value in summary.items():
        print(f"{name}: {value}")


if __name__ == "__main__":
    main()
