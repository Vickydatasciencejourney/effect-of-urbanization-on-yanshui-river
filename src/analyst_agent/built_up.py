"""Measure built-up area and population inside the basin from GHSL maps.

Each map is a grid of 100 m squares. A square holds the built-up surface inside
it, in square metres (0 to 10,000), or the number of residents. We add up the squares whose centre is inside
the official basin outline.

The maps use the Mollweide projection (EPSG:54009), which keeps areas correct.
The basin outline is in longitude and latitude, so we convert it first.
"""

import io
import json
import math
import struct
import zipfile

import numpy as np
from PIL import Image

from analyst_agent.db import DatabaseError

EARTH_RADIUS = 6378137.0   # metres, as used by EPSG:54009
NO_DATA = 65535
# GeoTIFF tags that say where the picture sits on the Earth.
_PIXEL_SIZE_TAG, _TIEPOINT_TAG = 33550, 33922


def to_mollweide(lon, lat):
    """Convert longitude and latitude (degrees) to Mollweide x, y (metres)."""
    target = math.pi * math.sin(math.radians(lat))
    theta = math.radians(lat)
    for _ in range(50):  # solve 2t + sin(2t) = pi sin(lat) by Newton's method
        slope = 2 + 2 * math.cos(2 * theta)
        if slope < 1e-12:
            break  # exactly at a pole
        theta -= (2 * theta + math.sin(2 * theta) - target) / slope
    x = 2 * math.sqrt(2) / math.pi * EARTH_RADIUS * math.radians(lon) * math.cos(theta)
    return x, math.sqrt(2) * EARTH_RADIUS * math.sin(theta)


def from_mollweide(x, y):
    """Convert Mollweide x, y (metres, arrays) back to longitude and latitude (degrees)."""
    theta = np.arcsin(y / (math.sqrt(2) * EARTH_RADIUS))
    lat = np.arcsin((2 * theta + np.sin(2 * theta)) / math.pi)
    lon = math.pi * x / (2 * math.sqrt(2) * EARTH_RADIUS * np.cos(theta))
    return np.degrees(lon), np.degrees(lat)


def inside_polygon(xs, ys, ring):
    """Which points are inside the outline? (Even-odd rule, vectorised.)"""
    inside = np.zeros(np.shape(xs), dtype=bool)
    for (xa, ya), (xb, yb) in zip(ring, ring[1:] + ring[:1]):
        if ya != yb:
            crosses = (ya > ys) != (yb > ys)
            inside ^= crosses & (xs < (xb - xa) * (ys - ya) / (yb - ya) + xa)
    return inside


def _read_outline(boundary_path):
    """Read the basin outline and convert it to map metres."""
    geometry = json.loads(boundary_path.read_text(encoding="utf-8"))["features"][0]["geometry"]
    if geometry["type"] != "Polygon" or len(geometry["coordinates"]) != 1:
        raise DatabaseError("The basin outline must be one simple polygon.")
    return [to_mollweide(lon, lat) for lon, lat in geometry["coordinates"][0]]


def _read_map(zip_path):
    """Return the bytes of the one map inside a zip file."""
    with zipfile.ZipFile(zip_path) as archive:
        names = [n for n in archive.namelist() if n.endswith(".tif")]
        if len(names) != 1:
            raise DatabaseError(f"{zip_path.name}: expected one map, found {len(names)}.")
        return archive.read(names[0])


def _window(ring, left, top, size, width, height, name):
    """The smallest block of squares that holds the basin: (x0, y0, x1, y1)."""
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    box = (int((min(xs) - left) // size), int((top - max(ys)) // size),
           int((max(xs) - left) // size) + 1, int((top - min(ys)) // size) + 1)
    if min(box) < 0 or box[2] > width or box[3] > height:
        raise DatabaseError(f"{name}: the basin is not fully on this map.")
    return box


def _values_inside(cells, box, ring, left, top, size):
    """The squares whose centre is inside the outline: (values, centre x, centre y)."""
    grid_x, grid_y = np.meshgrid(left + (np.arange(box[0], box[2]) + 0.5) * size,
                                 top - (np.arange(box[1], box[3]) + 0.5) * size)
    inside = inside_polygon(grid_x, grid_y, ring)
    return cells[inside], grid_x[inside], grid_y[inside]


def read_built_up(zip_path, ring):
    """The block of squares around an outline: (values, box, left, top, square width in m)."""
    data = _read_map(zip_path)
    limit, Image.MAX_IMAGE_PIXELS = Image.MAX_IMAGE_PIXELS, None  # the maps are large
    try:
        with Image.open(io.BytesIO(data)) as image:
            size = image.tag_v2[_PIXEL_SIZE_TAG][0]
            left, top = image.tag_v2[_TIEPOINT_TAG][3:5]
            box = _window(ring, left, top, size, image.width, image.height, zip_path.name)
            cells = np.asarray(image.crop(box)).astype(np.int64)
    finally:
        Image.MAX_IMAGE_PIXELS = limit
    return cells, box, left, top, size


def built_up_squares(zip_path, boundary_path):
    """Every square in the basin: (built-up m2, centre x, centre y, square width in m)."""
    ring = _read_outline(boundary_path)
    cells, box, left, top, size = read_built_up(zip_path, ring)
    values, x, y = _values_inside(cells, box, ring, left, top, size)
    if (values == NO_DATA).any():
        raise DatabaseError(f"{zip_path.name}: part of the basin has no data.")
    if not values.size or values.max() > size * size:
        raise DatabaseError(f"{zip_path.name}: built-up values are out of range.")
    return values, x, y, size


def measure_built_up(zip_path, boundary_path):
    """Return (built-up km2, basin km2 as counted on this grid)."""
    values, _, _, size = built_up_squares(zip_path, boundary_path)
    return values.sum() / 1e6, values.size * size * size / 1e6


# --- Population -------------------------------------------------------------
# The population maps are "BigTIFF" files holding 64-bit numbers, which Pillow
# cannot open directly. We read the file's own index, then let Pillow unpack
# each compressed tile by presenting it as a small picture of plain bytes.

_TAG_FORMATS = {3: "H", 4: "I", 12: "d", 16: "Q"}


def _read_bigtiff_tags(data):
    """Read the index of a BigTIFF file as {tag number: tuple of values}."""
    if data[:4] != b"II+\0":
        raise DatabaseError("This is not a BigTIFF map.")
    start = struct.unpack_from("<Q", data, 8)[0]
    tags = {}
    for i in range(struct.unpack_from("<Q", data, start)[0]):
        entry = start + 8 + 20 * i
        tag, kind, count = struct.unpack_from("<HHQ", data, entry)
        if kind in _TAG_FORMATS:
            layout = f"<{count}{_TAG_FORMATS[kind]}"
            # Short values sit inside the entry; long ones are stored elsewhere.
            small = struct.calcsize(layout) <= 8
            place = entry + 12 if small else struct.unpack_from("<Q", data, entry + 12)[0]
            tags[tag] = struct.unpack_from(layout, data, place)
    return tags


def _unpack_lzw(packed, width, height):
    """Unpack one LZW tile of width x height bytes."""
    fields = [(256, width), (257, height), (258, 8), (259, 5), (262, 1),
              (273, 8 + 2 + 12 * 9 + 4), (277, 1), (278, height), (279, len(packed))]
    header = b"II*\0" + struct.pack("<IH", 8, len(fields))
    header += b"".join(struct.pack("<HHII", tag, 4, 1, value) for tag, value in fields)
    with Image.open(io.BytesIO(header + struct.pack("<I", 0) + packed)) as image:
        return image.tobytes()


def population_squares(zip_path, boundary_path):
    """Every square in the basin: (residents, centre x, centre y, square width in m)."""
    ring, data = _read_outline(boundary_path), _read_map(zip_path)
    tags = _read_bigtiff_tags(data)
    if tags.get(258) != (64,) or tags.get(259) != (5,) or tags.get(317, (1,)) != (1,):
        raise DatabaseError(f"{zip_path.name}: unexpected map format.")
    width, height, tile_w, tile_h = (tags[t][0] for t in (256, 257, 322, 323))
    size, (left, top) = tags[_PIXEL_SIZE_TAG][0], tags[_TIEPOINT_TAG][3:5]
    box = _window(ring, left, top, size, width, height, zip_path.name)

    across = -(-width // tile_w)  # number of tiles per row, rounded up
    first_col, last_col = box[0] // tile_w, (box[2] - 1) // tile_w
    first_row, last_row = box[1] // tile_h, (box[3] - 1) // tile_h
    rows = []
    for row in range(first_row, last_row + 1):
        tiles = []
        for col in range(first_col, last_col + 1):
            start, length = tags[324][row * across + col], tags[325][row * across + col]
            raw = _unpack_lzw(data[start:start + length], tile_w * 8, tile_h)
            tiles.append(np.frombuffer(raw, "<f8").reshape(tile_h, tile_w))
        rows.append(np.hstack(tiles))
    x0, y0 = first_col * tile_w, first_row * tile_h
    cells = np.vstack(rows)[box[1] - y0:box[3] - y0, box[0] - x0:box[2] - x0]

    values, x, y = _values_inside(cells, box, ring, left, top, size)
    if not values.size or not np.isfinite(values).all() or values.min() < 0:
        raise DatabaseError(f"{zip_path.name}: part of the basin has no data.")
    return values, x, y, size


def measure_population(zip_path, boundary_path):
    """Return the modelled number of residents inside the basin."""
    return float(population_squares(zip_path, boundary_path)[0].sum())
