"""Tests for analyst_agent.research_db, using small MADE-UP rainfall data."""

import json
import sqlite3

import pytest

from analyst_agent.db import PROJECT_ROOT, DatabaseError, connect
from analyst_agent.research_db import (
    CONFIG_PATH,
    build_research_database,
    load_config,
    save_result,
    sha256_of,
)

INSIDE = ("120.15_23.00", "120.20_23.05")


def write_research_folder(root, change_rain=None):
    """Create a tiny fake research_data folder and return its config."""
    for folder in ("raw/rainfall", "raw/watershed_gis", "metadata", "processed"):
        (root / folder).mkdir(parents=True)

    # Two years, two points inside the basin and one outside.
    # Inside values are month*10 and month*20, so the basin average is month*15.
    lines = ["CityName,YY,MM,WGS84_Lon,WGS84_Lat,RainValue"]
    for year in (2001, 2002):
        for month in range(1, 13):
            for lon, lat, factor in (("120.15", "23.00", 10), ("120.20", "23.05", 20),
                                     ("121.00", "24.00", 999)):
                value = str(month * factor)
                if change_rain:
                    value = change_rain(year, month, f"{lon}_{lat}", value)
                lines.append(f"臺南市,{year},{month},{lon},{lat},{value}")
    rain = root / "raw/rainfall/rain.csv"
    rain.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    basin = root / "raw/watershed_gis/basin.zip"
    basin.write_bytes(b"fake shapefile")

    (root / "metadata/inventory.csv").write_text(
        "file_path,sha256\n"
        f"raw/rainfall/rain.csv,{sha256_of(rain)}\n"
        f"raw/watershed_gis/basin.zip,{sha256_of(basin)}\n", encoding="utf-8-sig")
    (root / "metadata/log.csv").write_text(
        "downloaded_at,file_path,source_url,result\n"
        "2026-12-09T13:11:18,raw/rainfall/rain.csv,https://example.test/rain,OK\n")
    (root / "metadata/sources.csv").write_text(
        "dataset,organisation,source_page,license,local_path,notes\n"
        "Fake rain,Test provider,https://example.test,Test licence,raw/rainfall/rain.csv,\n")
    header = "dataset,station_id,lon,lat,twd97_x,twd97_y,inside_yanshui_basin,notes\n"
    (root / "metadata/points.csv").write_text(
        header
        + "TCCIP 5 km grid point,120.15_23.00,120.15,23.0,1,2,True,\n"
        + "TCCIP 5 km grid point,120.20_23.05,120.2,23.05,3,4,True,\n"
        + "TCCIP 5 km grid point,121.00_24.00,121.0,24.0,5,6,False,\n"
        + "WRA rain gauge,X1,120.2,23.0,7,8,True,\n", encoding="utf-8-sig")
    (root / "processed/basin.geojson").write_text('{"type": "FeatureCollection", "features": []}')
    return {
        "root": root, "port": 0, "insufficient": {},
        "workspace": root / "processed/workspace.sqlite",
        "database": root / "processed/yanshui.sqlite",
        "inventory": root / "metadata/inventory.csv",
        "download_log": root / "metadata/log.csv",
        "data_sources": root / "metadata/sources.csv",
        "grid_points": root / "metadata/points.csv",
        "basin_boundary": root / "processed/basin.geojson",
        "rainfall": rain, "basin_shapefile": basin,
    }


@pytest.fixture
def config(tmp_path):
    return write_research_folder(tmp_path / "research_data")


def query(config, sql):
    conn = connect(config["database"], read_only=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_only_points_inside_the_basin_are_loaded(config):
    counts = build_research_database(config)
    assert counts["observations"] == 2 * 24
    assert counts["basin_monthly_rainfall"] == 24
    assert {row[0] for row in query(config, "SELECT station_id FROM stations")} == set(INSIDE)


def test_basin_average_and_results_are_correct(config):
    build_research_database(config)
    assert query(config, "SELECT rain_mm, n_points FROM basin_monthly_rainfall"
                         " WHERE year = 2001 AND month = 4") == [(60.0, 2)]
    results = dict(query(config, "SELECT result_key, value FROM analysis_results"))
    assert results["rain_mean_monthly"] == pytest.approx(97.5)     # 15 * mean(1..12)
    assert results["rain_mean_annual"] == pytest.approx(1170.0)    # 15 * sum(1..12)
    series = json.loads(query(config, "SELECT series_json FROM analysis_results"
                                      " WHERE series_json IS NOT NULL")[0][0])
    assert series["values"] == [15.0 * m for m in range(1, 13)]


def test_wet_season_is_may_to_october(config):
    build_research_database(config)
    wet = query(config, "SELECT DISTINCT month FROM basin_monthly_rainfall"
                        " WHERE season = 'wet' ORDER BY month")
    assert [row[0] for row in wet] == [5, 6, 7, 8, 9, 10]


def test_every_result_has_a_source(config):
    build_research_database(config)
    assert query(config, "SELECT COUNT(*) FROM analysis_results WHERE result_id NOT IN"
                         " (SELECT result_id FROM analysis_result_sources)") == [(0,)]
    assert query(config, "SELECT provider, url, accessed_date FROM sources"
                         " WHERE source_id = 1") == [
        ("Test provider", "https://example.test", "2026-12-09")]


def test_missing_value_stays_missing_and_is_never_zero(tmp_path):
    config = write_research_folder(
        tmp_path / "r",
        lambda y, m, sid, v: "NAN" if (y, m, sid) == (2001, 3, INSIDE[0]) else v)
    build_research_database(config)
    assert query(config, "SELECT value, value_raw FROM observations WHERE station_id ="
                         f" '{INSIDE[0]}' AND obs_datetime = '2001-03-01'") == [(None, "NAN")]
    assert query(config, "SELECT rain_mm, n_points FROM basin_monthly_rainfall"
                         " WHERE year = 2001 AND month = 3") == [(None, 1)]
    # 2001 is now incomplete, so only 2002 counts for the yearly average.
    assert query(config, "SELECT value FROM analysis_results"
                         " WHERE result_key = 'rain_mean_annual'") == [(1170.0,)]


def test_negative_rain_is_flagged_not_deleted(tmp_path):
    config = write_research_folder(
        tmp_path / "r",
        lambda y, m, sid, v: "-5" if (y, m, sid) == (2001, 3, INSIDE[0]) else v)
    build_research_database(config)
    assert query(config, "SELECT value FROM observations WHERE qc_flag = 'impossible'") == [(-5.0,)]
    assert query(config, "SELECT rain_mm FROM basin_monthly_rainfall"
                         " WHERE year = 2001 AND month = 3") == [(None,)]


def test_unreadable_value_stops_the_build(tmp_path):
    config = write_research_folder(
        tmp_path / "r", lambda y, m, sid, v: "oops" if sid == INSIDE[0] else v)
    with pytest.raises(DatabaseError, match="Unreadable rainfall value"):
        build_research_database(config)
    assert list((config["root"] / "processed").glob("yanshui*")) == []


def test_changed_raw_file_is_refused(config):
    with open(config["rainfall"], "a") as file:
        file.write("臺南市,2003,1,120.15,23.00,5\n")
    with pytest.raises(DatabaseError, match="has changed since it was downloaded"):
        build_research_database(config)
    assert not config["database"].exists()


def test_existing_database_is_never_replaced(config):
    build_research_database(config)
    before = sha256_of(config["database"])
    with pytest.raises(DatabaseError, match="already exists"):
        build_research_database(config)
    assert sha256_of(config["database"]) == before


def test_raw_files_are_not_modified(config):
    before = sha256_of(config["rainfall"])
    build_research_database(config)
    assert sha256_of(config["rainfall"]) == before


def test_duplicate_rows_are_refused(config):
    """The database itself blocks the same point and month twice."""
    build_research_database(config)
    conn = sqlite3.connect(config["database"])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO observations (station_id, obs_datetime, param_code,"
                     " value, resolution) SELECT station_id, obs_datetime, param_code,"
                     " value, resolution FROM observations LIMIT 1")
    conn.close()


@pytest.mark.parametrize("bad", [
    {"value": None, "series": None},
    {"value": 1.0, "series": {"labels": [1], "values": [1]}},
    {"series": {"labels": [1, 2], "values": [1]}},
    {"value": 1.0, "source_ids": []},
])
def test_save_result_rejects_incomplete_results(config, bad):
    build_research_database(config)
    conn = connect(config["database"])
    details = {"key": "k", "title": "t", "formula": "f", "why": "w", "inputs": "i",
               "limitations": "l", "created_by": "test", "source_ids": [1], **bad}
    with pytest.raises(ValueError):
        save_result(conn, **details)
    conn.close()


def test_a_local_file_can_point_to_another_folder(tmp_path):
    (tmp_path / "research.toml").write_text(CONFIG_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    shared = load_config(tmp_path / "research.toml")
    assert shared["root"] == PROJECT_ROOT / "data" / "yanshui"
    (tmp_path / "local.toml").write_text(f'research_data = "{tmp_path.as_posix()}"')
    assert load_config(tmp_path / "research.toml")["root"] == tmp_path


def test_real_config_file_can_be_read():
    config = load_config()
    assert config["database"].name == "yanshui.sqlite"
    assert "~" not in str(config["root"])
