"""Tests for compare, workspace and report, using MADE-UP numbers."""

import json

import numpy as np
import pytest

from analyst_agent import text_to_sql, workspace
from analyst_agent.compare import check_settings, compare, p_value
from analyst_agent.dashboard_server import get_dashboard_data
from analyst_agent.db import connect
from analyst_agent.report import build_report
from analyst_agent.research_db import load_config, sha256_of
from test_dashboard_server import call, config  # noqa: F401  (shared fixtures)

MONTHS = {"x": "RAIN", "y": "TEMP", "step": "month", "remove_season": False}


@pytest.fixture
def filled(config):  # noqa: F811
    """Temperature is exactly 2 x rainfall + 5, so the answer is known."""
    conn = connect(config["database"])
    with conn:
        conn.execute("INSERT INTO basin_monthly_temperature"
                     " SELECT year, month, season, 2 * rain_mm + 5 FROM basin_monthly_rainfall")
    conn.close()
    return config


def run(config, **changes):  # noqa: F811
    conn = connect(config["database"], read_only=True)
    try:
        return compare(conn, check_settings({**MONTHS, **changes}))
    finally:
        conn.close()


# --- Comparing --------------------------------------------------------------

def test_a_known_straight_line_is_found(filled):
    answer = run(filled)
    assert answer["n"] == 24 and answer["enough"]
    assert (answer["slope"], answer["intercept"]) == (pytest.approx(2), pytest.approx(5))
    assert answer["pearson"] == pytest.approx(1) and answer["spearman"] == pytest.approx(1)
    assert "not proof" in answer["finding"]


def test_too_little_data_gives_no_conclusion(filled):
    answer = run(filled, step="year")  # only two years
    assert not answer["enough"] and answer["finding"].startswith("Insufficient data available")
    assert "spearman" not in answer


def test_a_link_that_is_only_the_season_disappears(filled):
    # Both years are identical, so nothing is left once the season is removed.
    assert not run(filled, remove_season=True)["enough"]


def test_p_value_is_careful_with_similar_neighbours():
    random = np.random.default_rng(1)
    x, y = random.normal(size=100), random.normal(size=100)
    assert p_value(x, y, 0.3) == pytest.approx(0.0024, abs=0.002)
    slow = np.cumsum(random.normal(size=100))  # each value resembles the one before
    assert p_value(slow, slow, 0.3) > 0.1


@pytest.mark.parametrize("bad", [None, {}, {**MONTHS, "y": "RAIN"}, {**MONTHS, "x": "users; DROP"},
                                 {**MONTHS, "step": "day"}, {**MONTHS, "x": ["RAIN"]}])
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        check_settings(bad)


def test_a_paused_measurement_cannot_be_compared():
    with pytest.raises(ValueError):
        check_settings(MONTHS, blocked={"TEMP": "reason"})


# --- Notes and saved comparisons --------------------------------------------

def test_notes_are_saved_and_hidden(tmp_path):
    path = tmp_path / "w.sqlite"
    assert workspace.list_notes(path) == [] and not path.exists()
    first = workspace.add_note(path, "Hypothesis", "  More roads, faster floods  ")
    workspace.add_note(path, "Note", "second")
    assert [n["text"] for n in workspace.list_notes(path)] == ["second", "More roads, faster floods"]
    assert workspace.hide(path, "note", first) and not workspace.hide(path, "note", first)
    assert [n["text"] for n in workspace.list_notes(path)] == ["second"]


@pytest.mark.parametrize("kind, text", [("Joke", "x"), ("Note", "  "), ("Note", "x" * 4001), ("Note", 5)])
def test_bad_notes_are_refused(tmp_path, kind, text):
    with pytest.raises(ValueError):
        workspace.add_note(tmp_path / "w.sqlite", kind, text)


def post(call, address, body):  # noqa: F811
    status, data = call("POST", address, json.dumps(body))
    return status, json.loads(data)


def test_the_page_can_compare_save_and_remove(filled, call):  # noqa: F811
    before = sha256_of(filled["database"])
    assert post(call, "/api/compare", MONTHS)[1]["n"] == 24
    number = post(call, "/api/save", MONTHS)[1]["number"]
    assert post(call, "/api/save", MONTHS)[1]["number"] == number  # no second copy
    saved = [r for r in get_dashboard_data(filled)["results"] if r.get("saved_number")]
    assert len(saved) == 1 and saved[0]["value"] == pytest.approx(1)
    assert post(call, "/api/hide", {"what": "comparison", "number": number})[1] == {"hidden": True}
    assert not [r for r in get_dashboard_data(filled)["results"] if r.get("saved_number")]
    assert sha256_of(filled["database"]) == before  # the research database is never written to


@pytest.mark.parametrize("address, body", [
    ("/api/compare", {}), ("/api/save", {**MONTHS, "step": "day"}), ("/api/note", {"kind": "Note"}),
    ("/api/hide", {"what": "stations", "number": 1}), ("/api/hide", {"what": "note", "number": "1"}),
    ("/api/hide", {"what": "note", "number": True})])
def test_bad_page_requests_are_refused(call, address, body):  # noqa: F811
    assert post(call, address, body)[0] == 400


# --- Insufficient data ------------------------------------------------------

def test_a_paused_part_sends_no_conclusion(filled, monkeypatch, call):  # noqa: F811
    filled["insufficient"].update(LEVEL="why level", rain_mean_annual="why rain")
    data = get_dashboard_data(filled)
    paused = next(r for r in data["results"] if r["result_key"] == "rain_mean_annual")
    assert paused["insufficient"] == "why rain"
    assert paused["value"] is paused["series"] is paused["finding"] is None
    assert data["more"]["LEVEL"]["rows"] == []
    prompts = []
    monkeypatch.setattr(text_to_sql, "ask_model", lambda p: prompts.append(p) or "SELECT 1")
    post(call, "/api/ask", {"question": "What was the water level?"})
    assert "monthly_water_level" not in prompts[0]


def test_the_real_settings_pause_the_water_level():
    assert {"LEVEL", "level_at_same_flow"} <= set(load_config()["insufficient"])


# --- Report -----------------------------------------------------------------

def test_report_holds_results_notes_and_paused_parts(filled, call):  # noqa: F811
    workspace.add_note(filled["workspace"], "Note", "<script>alert(1)</script>")
    filled["insufficient"]["rain_mean_annual"] = "why rain"
    page = build_report(get_dashboard_data(filled))
    assert "97.5 mm" in page and "why rain" in page and "1,170" not in page
    assert "<script>" not in page and "&lt;script&gt;" in page
    status, data = call("GET", "/report")
    assert status == 200 and b"Yanshui River Basin" in data
