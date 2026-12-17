"""Extra map layers, checked with MADE-UP shapes and stations."""

import base64
import json

import numpy as np
import pandas as pd
import pytest

from analyst_agent import overlays
from analyst_agent.built_up import NO_DATA, from_mollweide, to_mollweide
from analyst_agent.dashboard_files import PAGE_FOLDER, make_file
from analyst_agent.db import DatabaseError
from analyst_agent.overlays import built_up_grid, subbasins, water_stations
from test_terrain import RING, write_shapefile


def test_mollweide_there_and_back():
    places = [(120.06, 22.88), (120.46, 23.18), (121.5, 25.0)]
    x, y = np.array([to_mollweide(*p) for p in places]).T
    assert np.allclose(np.column_stack(from_mollweide(x, y)), places, atol=1e-8)


def box(x, y, size):
    return [(x, y), (x, y + size), (x + size, y + size), (x + size, y), (x, y)]


def test_only_subbasins_inside_the_basin_are_kept(tmp_path):
    write_shapefile(tmp_path / "s.zip", 5, ["鹽水溪", "別的溪"],
                    [box(172000, 2548000, 2000), box(200000, 2560000, 2000)], "cp950", "RV_NAME")
    found = subbasins({"subbasins": tmp_path / "s.zip"}, RING)
    assert [(s["name"], s["name_en"], s["area_km2"]) for s in found] == [("鹽水溪", "Yanshui River", 4.0)]
    with pytest.raises(DatabaseError, match="No sub-basin"):
        subbasins({"subbasins": tmp_path / "s.zip"}, [(121, 24), (122, 24), (122, 25), (121, 24)])


def test_stations_with_another_basins_number_are_left_out(tmp_path):
    here, far = "175901.45 2550922.06", "200000 2560000"
    pd.DataFrame({
        "basinidentifier": ["1650H006", "1650H001", "1140H052", "1650H099"], "observatoryname": ["新市", "舊", "錯", "遠"],
        "rivername": ["鹽水溪"] * 2 + ["新店溪", "鹽水溪"], "observationstatus": ["現存", "已廢", "現存", "現存"],
        "establishdate": ["1991-01-01T00:00:00", "", "", ""], "alertlevel1": ["8.3", "", "", ""],
        "alertlevel2": ["7.3", "", "", ""], "locationaddress": [""] * 4,
        "locationbytwd97_xy": [here, here, here, far]}).to_csv(tmp_path / "w.csv", index=False)
    kept, left_out = water_stations({"water_stations": tmp_path / "w.csv"}, RING)
    assert [(s["id"], s["active"], s["since"], s["alert_1"]) for s in kept] == [
        ("1650H006", True, 1991, 8.3), ("1650H001", False, None, None)]      # missing stays missing
    assert [s["id"] for s in left_out] == ["1140H052"]


def test_built_up_share_and_missing_values(monkeypatch):
    def read(path, ring):
        xs, ys = zip(*ring)
        left, top = min(xs) // 100 * 100, max(ys) // 100 * 100 + 100
        shape = (int((top - min(ys)) // 100) + 1, int((max(xs) - left) // 100) + 1)
        cells = np.full(shape, 2500)
        cells[:shape[0] // 2] = NO_DATA                   # no satellite value in the northern half
        return cells, (0, 0, shape[1], shape[0]), left, top, 100

    monkeypatch.setattr(overlays, "read_built_up", read)
    share = np.frombuffer(base64.b64decode(built_up_grid("x.zip")), "u1").reshape(151, 201)
    assert set(share[:65].ravel()) == {overlays.NOT_KNOWN} and set(share[85:].ravel()) == {25}


def test_the_page_gets_an_empty_file_until_the_layers_are_built(tmp_path):
    config = {"map_overlays": tmp_path / "o.json"}
    assert json.loads(make_file(config, "data/overlays.json")[0]) == {}
    config["map_overlays"].write_text('{"townships": []}')
    assert json.loads(make_file(config, "data/overlays.json")[0]) == {"townships": []}
    terrain = json.loads((PAGE_FOLDER / "config.json").read_text(encoding="utf-8"))["terrain"]
    assert terrain["overlays"] == "data/overlays.json"
