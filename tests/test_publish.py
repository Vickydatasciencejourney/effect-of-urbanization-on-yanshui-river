"""Sharing the data and the website, and fetching the raw files again."""

import csv
import hashlib
import json
import re

import pytest

from analyst_agent import publish
from analyst_agent.db import PROJECT_ROOT, DatabaseError, connect
from analyst_agent.download_raw import download_all
from test_dashboard_page import page  # noqa: F401  (shared fixture)
from test_dashboard_server import config  # noqa: F401  (shared fixture)

SHARED = PROJECT_ROOT / "data" / "yanshui"


def test_only_the_newest_unpaused_results_are_shared(page, tmp_path):  # noqa: F811
    conn = connect(page["database"])
    with conn:
        conn.execute("INSERT INTO analysis_results (result_key, title, value, formula, why, inputs, limitations,"
                     " created_by) SELECT result_key, title, -1, formula, why, inputs, limitations, created_by"
                     " FROM analysis_results WHERE result_key = 'rain_mean_annual'")
    before = conn.execute("SELECT COUNT(*) FROM analysis_results").fetchone()[0]
    page["insufficient"]["rain_mean_monthly"] = "why"
    publish.share_database(page, tmp_path / "shared" / "y.sqlite")
    copy = connect(tmp_path / "shared" / "y.sqlite", read_only=True)
    shared = dict(copy.execute("SELECT result_key, value FROM analysis_results").fetchall())
    copy.close()
    assert shared["rain_mean_annual"] == -1 and "rain_mean_monthly" not in shared
    assert conn.execute("SELECT COUNT(*) FROM analysis_results").fetchone()[0] == before   # original untouched
    conn.close()


def test_missing_values_stay_empty_in_the_csv(page, tmp_path, monkeypatch):  # noqa: F811
    conn = connect(page["database"])
    with conn:
        conn.execute("UPDATE observations SET value = NULL WHERE obs_id = 1")
    conn.close()
    monkeypatch.setattr(publish, "TABLES", ["observations"])
    assert publish.share_tables(page["database"], tmp_path / "t") == {"observations": 48}
    with open(tmp_path / "t" / "observations.csv", encoding="utf-8-sig", newline="") as file:
        assert next(csv.DictReader(file))["value"] == ""


def test_the_shared_folder_cannot_overwrite_itself():
    with pytest.raises(DatabaseError, match="already the shared copy"):
        publish.publish({"root": SHARED})


def test_the_guide_matches_the_shared_tables():
    guide = (SHARED / "README.md").read_text(encoding="utf-8")
    stated = {name: int(rows.replace(",", "")) for name, rows in re.findall(r"^\| `(\w+)` \| ([\d,]+) \|", guide, re.M)}
    assert stated.keys() == set(publish.TABLES)
    for name, rows in stated.items():
        with open(SHARED / "tables" / f"{name}.csv", encoding="utf-8-sig", newline="") as file:
            assert len(list(csv.reader(file))) - 1 == rows, name


def test_nothing_private_is_in_the_shared_files():
    private = re.compile(r"/Users/|@gs\.|Downloads/|(?:api_key|token|password)=(?!…|\*)[A-Za-z0-9]", re.I)
    for folder in (SHARED, PROJECT_ROOT / "docs"):
        for path in folder.rglob("*"):
            if path.is_file() and "raw" not in path.parts and path.suffix not in (".sqlite", ".png", ""):
                found = private.search(path.read_text(encoding="utf-8-sig"))
                assert not found, f"{path.name}: {found and found.group()}"


def test_the_website_has_every_file_the_page_reads():
    site = PROJECT_ROOT / "docs"
    settings = json.loads((site / "config.json").read_text(encoding="utf-8"))
    terrain = settings["terrain"]
    for name in [*settings["files"].values(), *(terrain[k] for k in ("grid", "river", "basin", "overlays"))]:
        assert (site / name).stat().st_size > 1000, name
    assert settings["app"]["snapshot"]


def raw_study(tmp_path, name="raw/a.csv"):
    good = hashlib.sha256(b"good").hexdigest()
    (tmp_path / "i.csv").write_text(f"file_path,sha256\n{name},{good}\n")
    (tmp_path / "l.csv").write_text(f"file_path,source_url,result\n{name},https://example.org/a,OK\n")
    return {"root": tmp_path, "inventory": tmp_path / "i.csv", "download_log": tmp_path / "l.csv"}


def test_raw_files_are_checked_and_never_overwritten(tmp_path):
    study = raw_study(tmp_path)
    saved, present, problems = download_all(study, get=lambda _: b"changed")
    assert (saved, present) == (0, 0) and "has changed" in problems[0] and not (tmp_path / "raw").exists()
    assert download_all(study, get=lambda _: b"good") == (1, 0, [])
    (tmp_path / "raw/a.csv").write_bytes(b"mine")
    assert download_all(study, get=lambda _: b"good") == (0, 1, [])
    assert (tmp_path / "raw/a.csv").read_bytes() == b"mine"


def test_a_download_outside_the_raw_folder_is_refused(tmp_path):
    with pytest.raises(DatabaseError, match="Unexpected entry"):
        download_all(raw_study(tmp_path, "raw/../../evil"), get=lambda _: b"good")
