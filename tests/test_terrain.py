"""Tests for terrain, using MADE-UP heights and rivers."""

import json
import struct
import zipfile

import numpy as np
import pandas as pd
import pytest

from analyst_agent.dashboard_server import PAGE_PATH
from analyst_agent.db import DatabaseError
from analyst_agent.terrain import (
    basin_rivers, build_grid, cell_centres, compare_with_wells, height_at, read_shapes, simplify,
)
from test_dashboard_server import call, config  # noqa: F401  (shared fixtures)

# A square around the 新市 gauge (120.2769 E, 23.0583 N; 175901, 2550922 in metres).
RING = [(120.2, 23.0), (120.35, 23.0), (120.35, 23.1), (120.2, 23.1), (120.2, 23.0)]


def sloping_tiles():
    """Heights that rise 1 m per 0.01 degree east and 10 m per 0.1 degree north."""
    lon = 120 + (np.arange(3600) + 0.5) / 3600
    north = 24 - (np.arange(3600) + 0.5) / 3600
    tile = lambda lat: (lon[None, :] - 120) * 100 + (lat[:, None] - 22) * 100  # noqa: E731
    return tile(north), tile(north - 1)


def test_grid_puts_every_height_in_the_right_place():
    grid = build_grid(*sloping_tiles())
    assert grid.shape == (420, 600)
    lon, lat = cell_centres(grid)
    assert np.allclose(grid, (lon - 120) * 100 + (lat - 22) * 100)
    # The join between the two tiles at 23 degrees north must not show.
    assert height_at(grid, 120.25, 23.0) == pytest.approx(125, abs=0.01)
    assert height_at(grid, 120.31, 23.12) == pytest.approx(143, abs=0.01)


def test_simplify_keeps_corners_and_drops_straight_points():
    line = np.array([[0, 0], [50, 1], [100, 0], [100, 50], [100, 100]], dtype=float)
    assert simplify(line).tolist() == [[0, 0], [100, 0], [100, 100]]
    closed = np.array([[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]], dtype=float)
    assert len(simplify(closed)) == 5


def write_shapefile(path, kind, names, shapes, encoding, field):
    """Write the smallest shapefile our reader needs."""
    body = b""
    for number, points in enumerate(shapes, 1):
        xy = np.array(points, dtype="<f8")
        record = struct.pack("<i", kind) + bytes(32) + struct.pack("<iii", 1, len(points), 0) + xy.tobytes()
        body += struct.pack(">ii", number, len(record) // 2) + record
    table = struct.pack("<4xIHH20x", len(names), 32 + 32 + 1, 41)
    table += field.encode().ljust(11, b"\0") + b"C" + bytes(4) + bytes([40]) + bytes(15) + b"\r"
    for name in names:
        table += b" " + name.encode(encoding).ljust(40)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("r.shp", bytes(100) + body)
        archive.writestr("r.dbf", table)


def river_config(tmp_path, outside_name="鹽水溪"):
    here, far = (175900, 2550900), (200000, 2560000)  # inside the square, and far outside it

    def line(start):
        return [start, (start[0] + 500, start[1] + 300)]

    x, y = here
    area = [(x, y), (x + 90, y), (x + 90, y + 90), (x, y + 90), (x, y)]
    write_shapefile(tmp_path / "poly.zip", 5, ["鹽水溪", "別的河"], [area, area], "utf-8", "RIVER_NAME")
    write_shapefile(tmp_path / "line.zip", 3, ["鹽水溪", "許縣溪", outside_name],
                    [line(here), line(here), line(far)], "cp950", "NAME")
    return {"river_channels": tmp_path / "poly.zip", "river_lines": tmp_path / "line.zip"}


def test_chinese_names_are_read(tmp_path):
    shapes = read_shapes(river_config(tmp_path)["river_lines"], "cp950")
    assert [record["NAME"] for record, _ in shapes] == ["鹽水溪", "許縣溪", "鹽水溪"]


def test_a_river_with_the_same_name_elsewhere_is_left_out(tmp_path):
    found = basin_rivers(river_config(tmp_path), RING)
    kinds = [(f["geometry"]["type"], f["properties"]["kind"]) for f in found]
    assert kinds == [("Polygon", "main"), ("LineString", "main"), ("LineString", "stream")]
    lon, lat = found[1]["geometry"]["coordinates"][0]
    assert (lon, lat) == (pytest.approx(120.2769, abs=1e-3), pytest.approx(23.0583, abs=1e-3))


def test_no_main_river_is_an_error(tmp_path):
    with pytest.raises(DatabaseError, match="was not found"):
        basin_rivers(river_config(tmp_path), [(121, 24), (122, 24), (122, 25), (121, 25), (121, 24)])


def test_wells_without_a_surveyed_height_are_skipped(tmp_path):
    pd.DataFrame({"locationbytwd97": ["175901 2550922", "175905 2550925", "179000 2550922", "bad"],
                  "groundheight": ["130", "130", "0.0", "5"]}).to_csv(tmp_path / "w.csv", index=False)
    table = compare_with_wells({"wells": tmp_path / "w.csv"}, build_grid(*sloping_tiles()), RING)
    assert len(table) == 1  # two wells side by side count once; 0.0 and bad rows are skipped
    assert table["ours"].iloc[0] == pytest.approx(27.69 + 105.83, abs=0.1)


def test_map_layers_are_served(call, config):  # noqa: F811
    config["map_layers"] = config["root"] / "map.json"
    assert call("GET", "/api/map")[0] == 404
    config["map_layers"].write_text('{"terrain": 1}')
    status, data = call("GET", "/api/map")
    assert status == 200 and json.loads(data) == {"terrain": 1}


def test_the_page_no_longer_draws_made_up_terrain():
    page = PAGE_PATH.read_text(encoding="utf-8")
    assert "computeYanshuiElevationMeters" not in page and "RIVER_CHANNEL_COORDS" not in page
