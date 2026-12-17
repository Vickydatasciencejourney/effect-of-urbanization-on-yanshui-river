"""Tests for yearbook, built_up and river_analysis, using MADE-UP numbers."""

import calendar
import io
import json
import zipfile

import numpy as np
import pytest
from PIL import Image, TiffImagePlugin

from analyst_agent import river_analysis
from analyst_agent.built_up import inside_polygon, measure_built_up, to_mollweide
from analyst_agent.db import DatabaseError, connect
from analyst_agent.research_db import build_research_database, sha256_of
from analyst_agent.river_analysis import add_river_data, mann_kendall, sen_slope, spearman
from analyst_agent.yearbook import MONTHS, check_table, read_table, to_number
from test_research_db import query, write_research_folder

YEAR = 2001


def word(text, x, y):
    return {"text": text, "x0": x - 5, "x1": x + 5, "top": y, "bottom": y + 8}


def make_page(changes=None, checks=None):
    """Words of a fake yearbook page. Every day in month m has the value m."""
    changes = changes or {}
    words = [word(name.title() + ".", 100 + 50 * i, 0) for i, name in enumerate(MONTHS)]
    cells = {}
    for day in range(1, 32):
        words.append(word(str(day), 30, 10 * day + 10))
        for month in range(1, 13):
            if day <= calendar.monthrange(YEAR, month)[1]:
                cells[month, day] = changes.get((month, day), f"{month}.00")
                words.append(word(cells[month, day], 50 + 50 * month, 10 * day + 10))
    for row, (first, last) in enumerate([(1, 10), (11, 20), (21, 31), (1, 31)]):
        for month in range(1, 13):
            values = [to_number(t) for (m, d), t in cells.items() if m == month and first <= d <= last]
            text = "*" if None in values else f"{sum(values) / len(values):.2f}"
            text = (checks or {}).get((row, month), text)
            words.append(word(text, 50 + 50 * month, 340 + 20 * row))
    return words


# --- Reading the yearbook table ---------------------------------------------

def test_every_cell_is_read_into_the_right_month_and_day():
    days, checks = read_table(make_page({(8, 26): "357.28"}), YEAR)
    assert len(days) == 365
    assert days[8, 26] == "357.28" and days[2, 28] == "2.00"
    assert check_table(days, checks, YEAR) == 48


def test_star_is_missing_not_zero():
    days, checks = read_table(make_page({(3, 5): "*"}), YEAR)
    assert to_number(days[3, 5]) is None
    assert check_table(days, checks, YEAR) == 46  # that 10 days and that month have no figure


def test_a_misread_number_is_caught():
    days, checks = read_table(make_page(), YEAR)
    days[7, 4] = "70.0"
    with pytest.raises(DatabaseError, match="2001-07, days 1-10"):
        check_table(days, checks, YEAR)


def test_missing_mark_must_agree_with_the_book():
    days, checks = read_table(make_page(checks={(0, 1): "*"}), YEAR)
    with pytest.raises(DatabaseError, match="'\\*' mark"):
        check_table(days, checks, YEAR)


def test_a_lost_cell_is_caught():
    words = [w for w in make_page({(6, 30): "66.6"}) if w["text"] != "66.6"]
    with pytest.raises(DatabaseError, match="do not match the calendar"):
        read_table(words, YEAR)


def test_strange_text_is_refused():
    with pytest.raises(DatabaseError, match="Unreadable"):
        to_number("1.2.3")


# --- Statistics -------------------------------------------------------------

def test_spearman():
    assert spearman([1, 2, 3, 4], [1, 10, 100, 1000]) == pytest.approx(1)
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1)


def test_sen_slope_ignores_one_wild_value():
    assert sen_slope(range(2000, 2010), [2 * i for i in range(9)] + [500]) == pytest.approx(2)


def test_mann_kendall():
    assert mann_kendall(range(20)) < 0.001
    assert mann_kendall([5] * 10) == 1.0
    # By hand: S = 11, variance = 28.33, z = (11 - 1) / 5.323 = 1.879
    assert mann_kendall([1, 3, 2, 5, 4, 6]) == pytest.approx(0.0603, abs=1e-3)


# --- Built-up area ----------------------------------------------------------

def test_mollweide_known_points():
    assert to_mollweide(0, 0) == pytest.approx((0, 0))
    assert to_mollweide(0, 90)[1] == pytest.approx(2**0.5 * 6378137, rel=1e-6)
    assert to_mollweide(180, 0)[0] == pytest.approx(2 * 2**0.5 * 6378137)


def test_inside_polygon():
    ring = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert inside_polygon(np.array([5, 15]), np.array([5, 5]), ring).tolist() == [True, False]


def write_map(path, value):
    """A 100 x 100 map of 100 m squares near 0N 0E, all with the same value."""
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags[33550], tags.tagtype[33550] = (100.0, 100.0, 0.0), 12
    tags[33922], tags.tagtype[33922] = (0.0, 0.0, 0.0, -5000.0, 5000.0, 0.0), 12
    picture = io.BytesIO()
    Image.fromarray(np.full((100, 100), value, dtype=np.uint16)).save(picture, "TIFF", tiffinfo=tags)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("map.tif", picture.getvalue())


def write_square(path, half=0.02):
    ring = [[-half, -half], [half, -half], [half, half], [-half, half], [-half, -half]]
    path.write_text(json.dumps({"features": [{"geometry": {"type": "Polygon", "coordinates": [ring]}}]}))


def test_built_up_area(tmp_path):
    write_map(tmp_path / "map.zip", 2500)  # each 10,000 m2 square is a quarter built up
    write_square(tmp_path / "basin.geojson")
    built_up, basin = measure_built_up(tmp_path / "map.zip", tmp_path / "basin.geojson")
    assert built_up == pytest.approx(basin / 4)
    assert basin == pytest.approx(19.8, rel=0.03)  # 0.04 x 0.04 degrees at the equator


def test_built_up_refuses_no_data_and_a_basin_off_the_map(tmp_path):
    write_square(tmp_path / "basin.geojson")
    write_map(tmp_path / "map.zip", 65535)
    with pytest.raises(DatabaseError, match="no data"):
        measure_built_up(tmp_path / "map.zip", tmp_path / "basin.geojson")
    write_map(tmp_path / "map.zip", 1)
    write_square(tmp_path / "basin.geojson", half=1)
    with pytest.raises(DatabaseError, match="not fully on this map"):
        measure_built_up(tmp_path / "map.zip", tmp_path / "basin.geojson")


# --- Loading and results ----------------------------------------------------

@pytest.fixture
def config(tmp_path, monkeypatch):
    """A small research folder with two fake yearbooks and two fake maps."""
    config = write_research_folder(tmp_path / "research_data")
    root = config["root"]
    (root / "raw/river_discharge").mkdir()
    (root / "raw/urbanisation").mkdir()
    config.update(yearbook_folder=root / "raw/river_discharge",
                  built_up_folder=root / "raw/urbanisation",
                  discharge_csv=root / "processed/daily.csv")
    write_square(config["basin_boundary"])
    for year in (2001, 2002):
        name = f"WRA_hydrological_yearbook_{year}_water_level_discharge.pdf"
        (root / "raw/river_discharge" / name).write_bytes(str(year).encode())
    for year, value in ((1975, 1000), (2020, 2000)):
        write_map(root / f"raw/urbanisation/GHS_BUILT_S_E{year}_x.zip", value)
    with open(config["inventory"], "a") as file:
        for folder in ("river_discharge", "urbanisation"):
            for path in sorted((root / "raw" / folder).iterdir()):
                file.write(f"raw/{folder}/{path.name},{sha256_of(path)}\n")
    with open(config["grid_points"], "a") as file:
        file.write("WRA discharge station,1650H006,120.28,23.06,1,2,True,\n")

    def fake_extract(path, year):
        days, _ = read_table(make_page({(3, 5): "*"} if year == 2002 else {}), 2001)
        return [(m, d, to_number(t), t) for (m, d), t in sorted(days.items())], 46

    monkeypatch.setattr(river_analysis, "extract_daily_table", fake_extract)
    monkeypatch.setattr(river_analysis, "LAST_YEAR", 2002)
    monkeypatch.setattr(river_analysis, "YEARS_WITHOUT_TABLE", set())
    build_research_database(config)
    return config


def test_discharge_and_maps_are_loaded(config):
    summary = add_river_data(config)
    assert summary == {"loaded now": True, "days of discharge": 729, "built-up maps": 2}
    assert query(config, "SELECT mean_m3s, n_days FROM monthly_discharge"
                         " WHERE year = 2001 AND month = 4") == [(4.0, 30)]
    assert query(config, "SELECT mean_m3s, runoff_mm, n_days FROM monthly_discharge"
                         " WHERE year = 2002 AND month = 3") == [(None, None, 30)]
    # 1 m3/s for 31 days over 146.46 km2 is 18.29 mm of water.
    assert query(config, "SELECT runoff_mm FROM monthly_discharge WHERE year = 2001"
                         " AND month = 1")[0][0] == pytest.approx(18.29, abs=0.01)
    years = query(config, "SELECT year, percent_of_basin FROM built_up_area ORDER BY year")
    assert years == [(1975, pytest.approx(10)), (2020, pytest.approx(20))]
    assert len(config["discharge_csv"].read_text(encoding="utf-8-sig").splitlines()) == 731


def test_an_incomplete_year_has_no_yearly_figure(config):
    add_river_data(config)
    rows = query(config, "SELECT year, total_rain_mm, mean_flow_m3s FROM yearly_summary")
    assert rows == [(2001, pytest.approx(1170), pytest.approx(6.5)),
                    (2002, pytest.approx(1170), None)]


def test_running_again_only_refreshes_the_results(config):
    add_river_data(config)
    before = query(config, "SELECT COUNT(*) FROM observations")
    assert add_river_data(config)["loaded now"] is False
    assert query(config, "SELECT COUNT(*) FROM observations") == before


def test_results_are_stored_with_sources_and_limits(config):
    add_river_data(config)
    rows = query(config, "SELECT result_key, limitations, (SELECT COUNT(*) FROM"
                         " analysis_result_sources s WHERE s.result_id = r.result_id)"
                         " FROM analysis_results r WHERE created_by = 'river_analysis.py'")
    assert {r[0] for r in rows} == {"q_mean", "q_by_calendar_month", "rain_q_link",
                                    "rain_trend", "q_trend", "runoff_share", "built_up"}
    assert all(limits and count for _, limits, count in rows)


def test_a_failure_saves_nothing(config, monkeypatch):
    def broken(*args):
        raise DatabaseError("broken map")

    monkeypatch.setattr(river_analysis, "measure_built_up", broken)
    with pytest.raises(DatabaseError, match="broken map"):
        add_river_data(config)
    conn = connect(config["database"], read_only=True)
    assert conn.execute("SELECT COUNT(*) FROM observations WHERE param_code = 'Q'").fetchone() == (0,)
    conn.close()
    assert not config["discharge_csv"].exists()
