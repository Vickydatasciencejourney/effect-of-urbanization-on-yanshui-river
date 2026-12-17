"""Township figures, checked with MADE-UP squares and borders."""

import numpy as np
import pytest

from analyst_agent import townships
from analyst_agent.db import DatabaseError, connect
from analyst_agent.townships import OUTSIDE, assign, check_totals, refresh_townships

WEST, EAST = ("西區", "West"), ("東區", "East")


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def test_each_square_goes_to_the_township_that_holds_its_centre():
    x, y = np.array([50.0, 150.0, 250.0, 150.0]), np.array([50.0, 50.0, 50.0, 900.0])
    owner = assign(x, y, {WEST: [box(0, 0, 100, 100)], EAST: [box(100, 0, 300, 100)]})
    assert owner.tolist() == [0, 1, 1, -1]


def test_holes_and_separate_parts_are_respected():
    x, y = np.array([10.0, 50.0, 500.0]), np.array([10.0, 50.0, 50.0])
    parts = [box(0, 0, 100, 100), box(40, 40, 60, 60), box(450, 0, 550, 100)]   # area, hole, island
    assert assign(x, y, {WEST: parts}).tolist() == [0, -1, 0]


def test_overlapping_borders_are_refused():
    with pytest.raises(DatabaseError, match="overlap"):
        assign(np.array([5.0]), np.array([5.0]), {WEST: [box(0, 0, 10, 10)], EAST: [box(0, 0, 10, 10)]})


@pytest.fixture
def ready(tmp_path, monkeypatch):
    """A tiny database, with the reading of the large maps replaced."""
    folder = tmp_path / "maps"
    folder.mkdir()
    for kind in ("GHS_BUILT_S", "GHS_POP"):
        for year in (2000, 2020):
            (folder / f"{kind}_E{year}_x.zip").touch()
    config = {"root": tmp_path, "database": tmp_path / "r.sqlite", "districts": tmp_path / "d.zip",
              "built_up_folder": folder, "basin_boundary": None}
    conn = connect(config["database"])
    schema = (townships.PROJECT_ROOT / "sql" / "yanshui_schema.sql").read_text(encoding="utf-8")
    conn.executescript(schema)
    with conn:
        conn.execute("DROP TABLE township_urbanisation")      # a database made before this step
        conn.execute("INSERT INTO sources (file_name, provider) VALUES ('raw/urbanisation/GHS_x.zip', 'x')")
        conn.executemany("INSERT INTO built_up_area VALUES (?, ?, 1)", [(2000, 0.003), (2020, 0.012)])
        conn.executemany("INSERT INTO basin_population VALUES (?, ?)", [(2000, 30), (2020, 60)])
    conn.close()
    x, y = np.array([50.0, 150.0, 250.0]), np.array([50.0] * 3)
    maps = {"built": {2000: [1000, 1000, 1000], 2020: [2000, 5000, 5000]},
            "people": {2000: [10, 10, 10], 2020: [40, 10, 10]}, "x": x}

    def reader(kind):
        return lambda path, _: (np.array(maps[kind][int(path.name.split("_E")[1][:4])]), maps["x"]
                                if kind == "people" else x, y, 100)

    monkeypatch.setattr(townships, "verify_fingerprint", lambda *_: "ok")
    monkeypatch.setattr(townships, "add_source", lambda conn, config, path, sha: conn.execute(
        "INSERT INTO sources (file_name, provider) VALUES (?, 'x')", (path.name,)))
    monkeypatch.setattr(townships, "read_townships", lambda _: {
        WEST: [box(0, 0, 100, 100)], EAST: [box(100, 0, 300, 100)]})
    monkeypatch.setattr(townships, "built_up_squares", reader("built"))
    monkeypatch.setattr(townships, "population_squares", reader("people"))
    return config, maps


def table(config, sql):
    conn = connect(config["database"], read_only=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_figures_are_saved_and_a_second_run_changes_nothing(ready):
    config, _ = ready
    for _ in range(2):
        refresh_townships(config)
    saved = table(config, "SELECT district_en, year, area_km2, built_up_km2, residents"
                          " FROM township_urbanisation ORDER BY 1, 2")
    assert saved == [("East", 2000, 0.02, 0.002, 20), ("East", 2020, 0.02, 0.01, 20),
                     ("West", 2000, 0.01, 0.001, 10), ("West", 2020, 0.01, 0.002, 40)]
    assert table(config, "SELECT COUNT(*) FROM sources WHERE file_name = 'd.zip'") == [(1,)]
    finding = dict(table(config, "SELECT result_key, finding FROM analysis_results"))
    assert "2,000 people per km² in 2020" in finding["population_density"]      # 60 people / 0.03 km2
    assert "4,000 in West 西區 but only 1,000 in East 東區" in finding["population_density"]
    assert "East 東區 gained the most" in finding["township_built_up_growth"]


def test_nothing_is_saved_when_the_totals_disagree(ready):
    config, maps = ready
    maps["people"][2020] = [40, 10, 11]
    with pytest.raises(DatabaseError, match="2020: the townships give"):
        refresh_townships(config)
    assert not table(config, "SELECT name FROM sqlite_master WHERE name = 'township_urbanisation'")


def test_maps_that_do_not_line_up_are_refused(ready):
    config, maps = ready
    maps["x"] = maps["x"] + 1
    with pytest.raises(DatabaseError, match="do not line up"):
        refresh_townships(config)


def test_squares_outside_every_township_still_count_in_the_total(ready, monkeypatch):
    config, _ = ready
    monkeypatch.setattr(townships, "read_townships", lambda _: {
        WEST: [box(0, 0, 100, 100)], EAST: [box(100, 0, 200, 100)]})
    rows = refresh_townships(config)
    assert {r[1] for r in rows} == {"West", "East", OUTSIDE[1]}
    assert "Outside" not in "".join(f for f, in table(config, "SELECT finding FROM analysis_results"))
    check_totals(connect(config["database"], read_only=True), rows)
