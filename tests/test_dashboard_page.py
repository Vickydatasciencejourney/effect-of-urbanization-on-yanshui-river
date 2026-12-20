"""The new dashboard design: its files, its data and its wording."""

import csv
import io
import json
import re

import pytest

from analyst_agent.dashboard_files import PAGE_FOLDER, make_file, terrain_grid
from analyst_agent.db import connect
from analyst_agent.places import reach_of
from test_dashboard_server import call, config  # noqa: F401  (shared fixtures)

PLACES = {"120.15_23.00": "RG-02", "120.20_23.05": "RG-01"}


@pytest.fixture
def page(config):  # noqa: F811
    """A small research database plus a made-up map file."""
    import base64

    import numpy as np

    heights = np.full((420, 600), 123, dtype="<i2")  # 12.3 m everywhere
    config["map_layers"] = config["root"] / "map.json"
    config["map_layers"].write_text(json.dumps({
        "terrain": {"west": 120.0, "east": 120.5, "south": 22.85, "north": 23.2, "rows": 420, "cols": 600,
                    "decimetres": base64.b64encode(heights.tobytes()).decode()},
        "rivers": {"type": "FeatureCollection", "features": []},
        "places": {key: {"code": code, "name": "Place", "reach": "Midstream", "district": "D", "lat": 23.0,
                         "lon": 120.2, "elevation_m": 5, "land_use": "Farm", "built_up_pct": None}
                   for key, code in PLACES.items()}}))
    config["basin_boundary"].write_text('{"features": [{"properties": {"area_km2": 404.46}}]}')
    return config


def rows(content):
    return list(csv.DictReader(io.StringIO(content[0].decode("utf-8"))))


def test_observations_come_from_the_database(page):
    table = rows(make_file(page, "data/observations.csv"))
    assert len(table) == 48 and {r["station_id"] for r in table} == {"RG-01", "RG-02"}
    first = next(r for r in table if r["station_id"] == "RG-02")
    assert (first["param_code"], first["value"], first["unit"], first["qc_flag"]) == ("RAIN", "10.0", "mm", "ok")
    assert first["obs_datetime"].startswith("2001-01-01T")


def test_missing_values_are_left_out_not_shown_as_zero(page):
    conn = connect(page["database"])
    with conn:
        conn.execute("UPDATE observations SET value = NULL, qc_flag = 'unchecked' WHERE obs_id = 1")
        conn.execute("UPDATE observations SET value = -5, qc_flag = 'impossible' WHERE obs_id = 2")
    conn.close()
    table = rows(make_file(page, "data/observations.csv"))
    assert len(table) == 47
    assert [r["qc_flag"] for r in table if r["value"] == "-5.0"] == ["impossible"]


def test_stations_and_terrain_have_the_layout_the_design_needs(page):
    assert list(rows(make_file(page, "data/stations.csv"))[0])[:7] == [
        "station_id", "station_name", "reach", "district", "lat", "lon", "elevation_m"]
    grid = terrain_grid(page)
    assert len(grid["z"]) == grid["ncols"] * grid["nrows"] and set(grid["z"]) == {12.3}


def test_a_paused_result_sends_no_conclusion(page):
    page["insufficient"]["rain_mean_annual"] = "why"
    result = json.loads(make_file(page, "data/basin.json")[0])["results"]["rain_mean_annual"]
    assert result["insufficient"] == "why" and result["value"] is result["finding"] is None
    facts = json.loads(make_file(page, "config.json")[0])["facts"]
    assert "Average yearly rainfall" not in [f["label"] for f in facts]


def test_only_known_files_are_served(page, call):  # noqa: F811
    for name in ("../config/research.toml", "backup_before_new_design.html", "data/secret.csv"):
        assert make_file(page, name) is None
    assert call("GET", "/app.js")[0] == 200
    assert call("GET", "/data/stations.csv")[0] == 200


def test_the_page_is_live_and_holds_no_demo_data():
    settings = json.loads((PAGE_FOLDER / "config.json").read_text(encoding="utf-8"))
    assert settings["app"]["dataMode"] == "live"
    everything = "".join((PAGE_FOLDER / n).read_text(encoding="utf-8") for n in ("app.js", "config.json"))
    for old in ("YS-0", "41.3 km", "343 km", "placeholder terrain", "illustrative"):
        assert old not in everything
    enabled = {p["id"] for p in settings["pages"] if p["enabled"]}
    renderers = re.search(r"var RENDER = \{(.*?)\}", everything).group(1)
    assert enabled == set(re.findall(r"(\w+):", renderers))


def test_every_dimension_and_result_name_is_known():
    settings = json.loads((PAGE_FOLDER / "config.json").read_text(encoding="utf-8"))
    assert set(settings["paramDimension"].values()) <= {d["id"] for d in settings["dimensions"]}
    assert settings["parameters"]["GW_AMMONIA"]["rule"]["alert"] == 0.25


def test_reach_follows_the_river_from_east_to_west():
    assert [reach_of(lon) for lon in (120.35, 120.25, 120.15)] == ["Upstream", "Midstream", "Downstream"]


def test_both_themes_define_the_same_colours():
    """The dark colours are written twice in the CSS; they must never drift apart."""
    css = (PAGE_FOLDER / "styles.css").read_text(encoding="utf-8")

    def tokens(start):
        block = css[css.index(start) + len(start):]
        return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", block[:block.index("}")]))

    system = tokens(':root:not([data-theme="light"]) {')
    chosen = tokens(':root[data-theme="dark"] {')
    assert system == chosen and len(system) > 15
    fonts_and_shape = {"--font-body", "--font-head", "--radius"}
    assert set(tokens(":root {")) - set(system) == fonts_and_shape


def test_the_3d_earth_is_set_up_and_sends_no_research_data():
    earth = json.loads((PAGE_FOLDER / "config.json").read_text(encoding="utf-8"))["earth"]
    assert [v["label"] for v in earth["views"]] == ["Earth", "Taiwan", "Tainan", "Yanshui basin"]
    assert "@5.24.2/" in earth["library"] and "@5.24.2/" in earth["style"]   # a fixed, tested version
    for source in ("world", "photos", "heights"):
        address = earth[source]["tiles"]
        assert address.startswith("https://") and "key" not in address.lower() and earth[source]["credit"]
        assert set(re.findall(r"\{(\w+)\}", address)) == {"x", "y", "z"}     # only the map position is sent


def test_earlier_versions_are_never_served(page):
    assert make_file(page, "backup_before_3d_earth/app.js") is None


def test_every_website_file_is_served_as_saved(page):
    from analyst_agent.dashboard_files import STATIC_FILES
    for name in STATIC_FILES:
        content, kind = make_file(page, name)
        assert content == (PAGE_FOLDER / name).read_bytes() and kind
    assert make_file(page, "og.png")[1] == "image/png"


def test_groundwater_file_compares_the_same_wells(page):
    data = json.loads(make_file(page, "data/groundwater.json")[0])
    assert set(data) == {"periods", "ammonia", "chloride", "chloride_by_year"}
    for well in data["ammonia"] + data["chloride"]:
        assert well["early"] is not None and well["late"] is not None
