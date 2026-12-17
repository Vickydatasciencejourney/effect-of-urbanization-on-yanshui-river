"""Tests for clean_datasets and more_analysis, using MADE-UP numbers."""

import io
import struct
import zipfile

import numpy as np
import pandas as pd
import pytest
from PIL import Image

from analyst_agent.built_up import measure_population
from analyst_agent.clean_datasets import (
    SUBSTANCES, CleaningLog, clean_census, clean_floods, clean_groundwater, clean_land_use,
    clean_temperature, monthly_level, twd97_to_lonlat,
)
from analyst_agent.db import DatabaseError, get_schema_text
from analyst_agent.research_db import sha256_of
from analyst_agent.yearbook import parse_sediment
from test_river_analysis import write_square

# Healthy fresh water: positive charge 2+1+2+0.1 = about 5.1, so about 510 uS/cm.
GOOD = {"ph": 7.2, "temperature": 26, "conductivity": 510, "chloride": 40, "sodium": 46,
        "potassium": 3.9, "calcium": 40, "magnesium": 12.2, "sulfate": 30, "ammonia": 1.5,
        "nitrate": 0.2, "arsenic": 0.01, "iron": 0.5, "manganese": 0.1, "organic_carbon": 2}


def samples(*changes, dates=None):
    """Raw groundwater rows: the healthy sample with some values changed."""
    columns = {name: raw for raw, (name, _) in SUBSTANCES.items()}
    rows = []
    for i, change in enumerate(changes):
        row = {columns[k]: str(v) if v is not None else None for k, v in {**GOOD, **change}.items()}
        rows.append({**row, "wellidentifier": f"W{i}",
                     "samplingtime": (dates or ["2013-05-01"] * len(changes))[i] + "T00:00:00"})
    return pd.DataFrame(rows, dtype=object)


def result(*changes, **options):
    table = clean_groundwater(samples(*changes, **options), CleaningLog())
    return table.set_index(["well_id", "substance"])


def test_a_healthy_sample_passes_every_check():
    assert set(result({})["qc_flag"]) == {"ok"}


def test_missing_code_becomes_missing_and_raw_text_is_kept():
    row = result({"arsenic": -999999.0}).loc[("W0", "arsenic")]
    assert pd.isna(row["value"]) and row["value_raw"] == "-999999.0" and row["qc_flag"] == "unchecked"


def test_negative_concentration_is_impossible():
    assert result({"nitrate": -0.1}).loc[("W0", "nitrate"), "qc_flag"] == "impossible"


def test_conductivity_unit_is_converted_only_when_the_salts_agree():
    table = result({"conductivity": 0.51}, {"conductivity": 5})
    assert table.loc[("W0", "conductivity"), "value"] == pytest.approx(510)
    assert table.loc[("W0", "conductivity"), "qc_flag"] == "ok"
    assert table.loc[("W1", "conductivity"), "value"] == 5  # 5,000 would not fit the salts
    assert table.loc[("W1", "conductivity"), "qc_flag"] == "suspect"


def test_salts_in_the_wrong_unit_are_flagged_not_converted():
    table = result({"sodium": 2, "calcium": 2, "magnesium": 1, "potassium": 0.1, "chloride": 1})
    assert table.loc[("W0", "sodium"), ["value", "qc_flag"]].tolist() == [2, "suspect"]
    assert table.loc[("W0", "conductivity"), "qc_flag"] == "ok"


def test_swapped_columns_and_meter_limit_are_flagged():
    table = result({"sodium": 10, "potassium": 80}, {"conductivity": 20000}, {},
                   dates=["2024-07-01", "2010-08-10", "2006-05-01"])
    assert table.loc[("W0", "potassium"), "qc_flag"] == "suspect"
    assert table.loc[("W1", "conductivity"), "qc_flag"] == "suspect"
    assert table.loc[("W2", "ammonia"), "qc_flag"] == "suspect"
    assert table.loc[("W2", "ph"), "qc_flag"] == "ok"


def test_text_in_a_number_column_stops_the_cleaning():
    with pytest.raises(DatabaseError, match="not a number"):
        result({"iron": "ND"})


def test_sediment_rows_and_their_built_in_check():
    text = "No. Month Day\n1 1 4 0.50 100.00 4.32 2 8 7 10.00 200.00 999.00\n417"
    rows = parse_sediment(text, 2001)
    assert rows == [(1, 4, 0.5, 100.0, 4.32, True), (8, 7, 10.0, 200.0, 999.0, False)]
    with pytest.raises(DatabaseError, match="not numbered"):
        parse_sediment("1 1 4 0.50 100.00 4.32\n3 2 4 0.50 100.00 4.32", 2001)
    with pytest.raises(DatabaseError, match="impossible"):
        parse_sediment("1 2 30 0.50 100.00 4.32", 2001)


def test_a_month_with_a_missing_day_has_no_average():
    level = pd.DataFrame({"date": [f"2001-02-{d:02d}" for d in range(1, 29)]
                          + [f"2001-04-{d:02d}" for d in range(1, 31)], "value": 2.0})
    level.loc[3, "value"] = np.nan
    assert monthly_level(level) == [(2001, 2, "dry", None, None, 27), (2001, 4, "dry", 2.0, 2.0, 30)]


def test_temperature_keeps_missing_values_missing(tmp_path):
    (tmp_path / "t.csv").write_text("YY,MM,WGS84_Lon,WGS84_Lat,TempValue\n1960,1,120.15,23.00,NAN\n"
                                    "1960,2,120.15,23.00,17.5\n1960,2,121.00,24.00,9\n")
    (tmp_path / "p.csv").write_text("dataset,station_id,inside_yanshui_basin\n"
                                    "TCCIP 5 km grid point,120.15_23.00,True\n")
    data = clean_temperature({"temperature": tmp_path / "t.csv", "grid_points": tmp_path / "p.csv"},
                             CleaningLog())
    assert data["qc_flag"].tolist() == ["unchecked", "ok"] and pd.isna(data["value"].iloc[0])


def test_twd97_conversion_matches_a_known_station():
    # The 新市 gauge, as published in both systems.
    lon, lat = twd97_to_lonlat(np.array([175901.45]), np.array([2550922.06]))
    assert (lon[0], lat[0]) == (pytest.approx(120.276876, abs=1e-5), pytest.approx(23.0583, abs=1e-5))


def test_floods_count_places_inside_once(tmp_path):
    write_square(tmp_path / "b.geojson", half=0.5)
    text = (tmp_path / "b.geojson").read_text()
    for old, new in (("-0.5, -0.5", "120, 22.5"), ("0.5, -0.5", "121, 22.5"),
                     ("0.5, 0.5", "121, 23.5"), ("-0.5, 0.5", "120, 23.5")):
        text = text.replace(f"[{old}]", f"[{new}]")
    (tmp_path / "b.geojson").write_text(text)
    (tmp_path / "f.csv").write_text("FID,year,X_97,Y_97,source\n0,2021,175901,2550922,EMIC\n"
                                    "1,2021,175901,2550922,EMIC\n2,2021,305578,2770657,EMIC\n")
    counts = clean_floods({"floods": tmp_path / "f.csv", "basin_boundary": tmp_path / "b.geojson"},
                          CleaningLog())
    assert counts.values.tolist() == [[2021, "EMIC", 1]]


def test_census_names_with_wide_spaces_match(tmp_path):
    districts = ["東　區"] + [f"第{i}區" for i in range(36)]
    body = "".join(f"<r><a>　　{d}</a><b>1000</b><c/><d/><e>10.0</e></r>" for d in districts)
    (tmp_path / "c.xml").write_text("﻿﻿<d>" + body + "</d>", encoding="utf-8")
    (tmp_path / "s.csv").write_text("district,approx_km2_in_basin\n東區,5\noutside Tainan,0.1\n")
    config = {"census": tmp_path / "c.xml", "district_share": tmp_path / "s.csv"}
    table = clean_census(config, CleaningLog()).set_index("district")
    assert table.loc["東區", "percent_in_basin"] == 50
    (tmp_path / "s.csv").write_text("district,approx_km2_in_basin\n西區,5\n")
    with pytest.raises(DatabaseError, match="missing from the census"):
        clean_census(config, CleaningLog())


def test_land_use_is_grouped_and_scaled(tmp_path):
    folder = tmp_path / "raw/land_use"
    folder.mkdir(parents=True)
    path = folder / "NLSC_landuse_stats_township_2016-2017_L2_1.csv"
    codes = [f"類{i:02d}01用地面積" for i in range(1, 10)]
    path.write_text("縣市,鄉鎮市,面積單位," + ",".join(codes) + "\n臺南市,東區,公頃,"
                    + ",".join(["200"] + ["100"] * 8) + "\n", encoding="utf-8-sig")
    (tmp_path / "i.csv").write_text(f"file_path,sha256\nraw/land_use/{path.name},{sha256_of(path)}\n")
    (tmp_path / "s.csv").write_text("district,approx_km2_in_basin\n東區,5\n")
    table = clean_land_use({"land_use_folder": folder, "district_share": tmp_path / "s.csv",
                            "inventory": tmp_path / "i.csv", "root": tmp_path}, CleaningLog())
    farm = table.set_index("class_name").loc["agriculture"]
    assert farm["area_km2"] == pytest.approx(1) and farm["percent"] == pytest.approx(20)


def test_population_map(tmp_path):
    """Build a tiny BigTIFF: one 256 x 256 tile where every square holds 2 people."""
    picture = io.BytesIO()
    raw = np.full((256, 256), 2.0, dtype="<f8").tobytes()
    Image.frombytes("L", (2048, 256), raw).save(picture, "TIFF", compression="tiff_lzw",
                                                tiffinfo={278: 256})
    with Image.open(picture) as image:
        start, length = image.tag_v2[273][0], image.tag_v2[279][0]
    tile = picture.getvalue()[start:start + length]
    if image.tag_v2.get(317, 1) != 1:
        pytest.skip("This Pillow version writes a format the test cannot use.")

    tags = [(256, 3, [256]), (257, 3, [256]), (258, 3, [64]), (259, 3, [5]), (322, 3, [256]),
            (323, 3, [256]), (324, 16, [0]), (325, 16, [length]), (33550, 12, [100.0, 100.0, 0.0]),
            (33922, 12, [0.0, 0.0, 0.0, -12800.0, 12800.0, 0.0])]
    extra_at = 16 + 8 + 20 * len(tags) + 8
    entries, extra = b"", b""
    tile_at = extra_at + 72
    for tag, kind, values in tags:
        if tag == 324:
            values = [tile_at]
        packed = struct.pack(f"<{len(values)}{ {3: 'H', 12: 'd', 16: 'Q'}[kind] }", *values)
        if len(packed) > 8:
            extra += packed
            packed = struct.pack("<Q", extra_at + len(extra) - len(packed))
        entries += struct.pack("<HHQ", tag, kind, len(values)) + packed.ljust(8, b"\0")
    data = (b"II+\0" + struct.pack("<HHQQ", 8, 0, 16, len(tags)) + entries + struct.pack("<Q", 0))
    data += extra + tile
    with zipfile.ZipFile(tmp_path / "p.zip", "w") as archive:
        archive.writestr("map.tif", data)
    write_square(tmp_path / "basin.geojson")
    people = measure_population(tmp_path / "p.zip", tmp_path / "basin.geojson")
    assert people == pytest.approx(2 * 1980, rel=0.03)  # about 19.8 km2 of 100 m squares


def test_schema_can_be_limited_to_some_tables(tmp_path):
    from analyst_agent.db import connect, create_tables
    conn = connect(tmp_path / "x.db")
    create_tables(conn)
    conn.close()
    text = get_schema_text(tmp_path / "x.db", ["orders"])
    assert "CREATE TABLE orders" in text and "CREATE TABLE customers" not in text
    with pytest.raises(DatabaseError, match="Unknown tables"):
        get_schema_text(tmp_path / "x.db", ["nothing"])
