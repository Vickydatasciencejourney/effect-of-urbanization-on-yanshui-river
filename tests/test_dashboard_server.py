"""Tests for analyst_agent.dashboard_server, using MADE-UP data and a fake model."""

import http.client
import json
import threading

import pytest

from analyst_agent import text_to_sql
from analyst_agent.db import connect
from analyst_agent.dashboard_server import PAGE_PATH, make_server
from analyst_agent.research_db import build_research_database, save_result, sha256_of
from test_research_db import write_research_folder


@pytest.fixture
def config(tmp_path):
    config = write_research_folder(tmp_path / "research_data")
    build_research_database(config)
    return config


@pytest.fixture
def call(config):
    """Start the real server on a free port; returns a function that calls it."""
    server = make_server(config)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def send(method, path, body=None, headers=None):
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        send_headers = {"Host": f"localhost:{port}", "Content-Type": "application/json"}
        send_headers.update(headers or {})
        client.request(method, path, body, send_headers)
        reply = client.getresponse()
        data = reply.read()
        client.close()
        return reply.status, data

    yield send
    server.shutdown()
    server.server_close()


def ask(call, question):
    status, data = call("POST", "/api/ask", json.dumps({"question": question}))
    return status, json.loads(data)


def test_page_is_served(call):
    status, data = call("GET", "/dashboard.html")
    assert status == 200
    assert data == PAGE_PATH.read_bytes()


def test_story_page_is_the_front_page(call):
    status, data = call("GET", "/")
    assert status == 200
    assert b"dashboard.html" in data and data == (PAGE_PATH.parent / "index.html").read_bytes()


def test_dashboard_data_comes_from_the_database(call):
    status, data = call("GET", "/api/dashboard")
    data = json.loads(data)
    assert status == 200
    assert len(data["stations"]) == 2
    assert len(data["observations"]) == 48
    assert data["basin_monthly"][0] == {"year": 2001, "month": 1, "rain_mm": 15.0}
    assert {r["result_key"] for r in data["results"]} == {
        "rain_mean_monthly", "rain_mean_annual", "rain_mean_by_calendar_month"}
    assert all(r["source_ids"] for r in data["results"])


def test_a_new_calculation_appears_and_replaces_the_older_one(call, config):
    for value in (1.0, 2.0):
        conn = connect(config["database"])
        with conn:
            save_result(conn, key="new", title="New", value=value, formula="f", why="w",
                        inputs="i", limitations="l", created_by="test", source_ids=[1])
        conn.close()
    results = json.loads(call("GET", "/api/dashboard")[1])["results"]
    assert [r["value"] for r in results if r["result_key"] == "new"] == [2.0]


def test_question_is_answered_from_the_research_database(call, monkeypatch):
    prompts = []

    def fake_model(prompt):
        prompts.append(prompt)
        return "```sql\nSELECT AVG(rain_mm) AS avg_mm FROM basin_monthly_rainfall\n```"

    monkeypatch.setattr(text_to_sql, "ask_model", fake_model)
    status, data = ask(call, "Average monthly rainfall?")
    assert status == 200 and data["ok"]
    assert data["columns"] == ["avg_mm"] and data["rows"] == [[97.5]]
    assert "basin_monthly_rainfall" in prompts[0]
    assert "customers" not in prompts[0]  # practice tables never reach the research agent


def test_sql_that_changes_data_is_refused(call, config, monkeypatch):
    before = sha256_of(config["database"])
    monkeypatch.setattr(text_to_sql, "ask_model",
                        lambda prompt: "WITH x AS (SELECT 1) DELETE FROM observations")
    _, data = ask(call, "Delete everything")
    assert not data["ok"] and data["error_stage"] == "database"
    assert sha256_of(config["database"]) == before


@pytest.mark.parametrize("body", ["", "not json", "[]", '{"question": 5}', "{}",
                                  json.dumps({"question": "x" * 501})])
def test_bad_requests_are_refused(call, body):
    assert call("POST", "/api/ask", body)[0] == 400


def test_other_websites_cannot_use_it(call):
    assert call("GET", "/api/dashboard", headers={"Host": "evil.example"})[0] == 403
    assert call("POST", "/api/ask", '{"question": "hi"}',
                {"Origin": "https://evil.example"})[0] == 403
    assert call("POST", "/api/ask", '{"question": "hi"}',
                {"Content-Type": "text/plain"})[0] == 415


def test_unknown_address_and_file_paths_are_refused(call):
    assert call("GET", "/../config/research.toml")[0] == 404


def test_page_has_no_typed_in_placeholder_numbers():
    """The page must get its numbers from the database, not from the old example."""
    page = PAGE_PATH.read_text(encoding="utf-8")
    assert "RAW_SERIES" not in page
    assert "YS-01" not in page
