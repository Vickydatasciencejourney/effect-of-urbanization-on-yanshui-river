"""A small local program that connects the dashboard page to the database and Qwen.

A web page cannot open a SQLite file or talk to Qwen by itself, so this sits in
the middle. It only listens on this computer. It only reads the research
database; your notes and saved comparisons go to a separate workspace file.

Addresses:
    GET  /               the dashboard page, and the files it reads (config.json, data/...)
    GET  /api/dashboard  rainfall, discharge, results, sources, basin outline
    GET  /api/map        real elevation and river lines for the map
    GET  /report         a printable report
    POST /api/ask        {"question": "..."} answered by the AI agent
    POST /api/compare    compare two measurements
    POST /api/save       save a comparison
    POST /api/note       save a research note
    POST /api/hide       hide a note or a saved comparison

Run from the project folder, then open http://localhost:8765
    PYTHONPATH=src "../../Downloads/hydrodynamic of wave/river yenshui raw data/research_data/.venv/bin/python" -m analyst_agent.dashboard_server
"""

import json
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from analyst_agent import workspace
from analyst_agent.compare import MEASURES, as_result, check_settings, compare
from analyst_agent.dashboard_files import make_file
from analyst_agent.db import PROJECT_ROOT, DatabaseError, connect
from analyst_agent.report import build_report
from analyst_agent.research_db import load_config
from analyst_agent.text_to_sql import answer_question

PAGE_PATH = PROJECT_ROOT / "dashboard" / "index.html"
MAX_REQUEST_BYTES = 20_000
MAX_QUESTION_LENGTH = 500

# The tables Qwen is told about. It answers better without the raw and log tables.
AGENT_TABLES = [
    "yearly_summary", "basin_monthly_rainfall", "monthly_discharge", "monthly_water_level",
    "basin_monthly_temperature", "sediment_samples", "groundwater_quality", "built_up_area",
    "basin_population", "land_use", "flood_reports",
]
# Groundwater substances offered in the Measurement list.
GROUNDWATER = ["ammonia", "conductivity", "nitrate", "arsenic", "ph"]


def _rows(conn, sql):
    """Run a fixed query and return a list of dictionaries."""
    cursor = conn.execute(sql)
    names = [item[0] for item in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _more_measurements(conn):
    """Temperature, water level, suspended solids and groundwater, in one shape.

    Each has stations, rows of (station, date, value, flag) and, for regular
    monthly data, an overall series of (year, month, value).
    """
    gauge = _rows(conn, "SELECT station_id, name_zh || ' gauge' AS name, lon, lat FROM stations"
                        " WHERE station_type = 'discharge' ORDER BY station_id LIMIT 1")
    gauge_id = gauge[0]["station_id"] if gauge else None

    def rows(sql, *values):
        return conn.execute(sql, values).fetchall()

    more = {
        "TEMP": {
            "stations": None,  # the same grid points as rainfall
            "rows": rows("SELECT station_id, obs_datetime, value, qc_flag FROM observations"
                         " WHERE param_code = 'AT' ORDER BY obs_datetime, station_id"),
            "overall": rows("SELECT year, month, mean_c FROM basin_monthly_temperature"
                            " ORDER BY year, month"),
        },
        "LEVEL": {
            "stations": gauge,
            "rows": rows("SELECT ?, printf('%d-%02d-01', year, month), mean_level_m,"
                         " CASE WHEN mean_level_m IS NULL THEN 'days missing' ELSE 'ok' END"
                         " FROM monthly_water_level ORDER BY year, month", gauge_id),
            "overall": rows("SELECT year, month, mean_level_m FROM monthly_water_level"
                            " ORDER BY year, month"),
        },
        "SS": {
            "stations": gauge,
            "rows": rows("SELECT ?, sample_date, suspended_mg_l, qc_flag FROM sediment_samples"
                         " ORDER BY sample_date", gauge_id),
            "overall": None,
        },
    }
    sites = _rows(conn, "SELECT g.site AS station_id, g.site AS name, AVG(s.lon) AS lon, AVG(s.lat) AS lat"
                        " FROM (SELECT DISTINCT site, well_id FROM groundwater_quality) g"
                        " JOIN stations s ON s.station_id = g.well_id GROUP BY g.site ORDER BY lon")
    for substance in GROUNDWATER:
        more["GW_" + substance.upper()] = {
            "stations": sites,
            "rows": rows("SELECT site, sample_date, value, qc_flag FROM groundwater_quality"
                         " WHERE substance = ? ORDER BY sample_date, well_id", substance),
            "overall": None,
        }
    return more


def get_dashboard_data(config):
    """Collect everything the page shows. Reads only."""
    conn = connect(config["database"], read_only=True)
    try:
        stations = _rows(conn, "SELECT station_id, name_en AS name, lon, lat FROM stations"
                               " WHERE station_type = 'grid_point' ORDER BY lon, lat DESC")
        observations = conn.execute(
            "SELECT station_id, obs_datetime, value, qc_flag FROM observations"
            " WHERE param_code = 'RAIN' ORDER BY obs_datetime, station_id"
        ).fetchall()
        basin = _rows(conn, "SELECT year, month, rain_mm FROM basin_monthly_rainfall"
                            " ORDER BY year, month")
        gauges = _rows(conn, "SELECT station_id, name_zh, name_en AS name, lon, lat FROM stations"
                             " WHERE station_type = 'discharge' ORDER BY station_id")
        discharge = _rows(conn, "SELECT year, month, mean_m3s FROM monthly_discharge"
                                " ORDER BY year, month")
        more = _more_measurements(conn)
        basin_years = {
            "BUILT": conn.execute("SELECT year, built_up_km2 FROM built_up_area ORDER BY year").fetchall(),
            "PEOPLE": conn.execute("SELECT year, residents / 1000 FROM basin_population ORDER BY year").fetchall(),
            "FLOOD": conn.execute("SELECT year, SUM(places) FROM flood_reports GROUP BY year ORDER BY year").fetchall(),
        }
        cleaning = {
            "summary": _rows(conn, "SELECT * FROM cleaning_summary"),
            "log": _rows(conn, "SELECT dataset, problem, rows_affected, action, reason"
                               " FROM cleaning_logs ORDER BY log_id"),
        }
        periods = _rows(conn, "SELECT label, start_year, end_year FROM periods ORDER BY period_id")
        sources = _rows(conn, "SELECT source_id, file_name, provider, dataset_name, url,"
                              " accessed_date, license, sha256 FROM sources ORDER BY source_id")
        # Only the newest result for each key is shown; older ones stay stored.
        results = _rows(conn, "SELECT * FROM analysis_results WHERE result_id IN"
                              " (SELECT MAX(result_id) FROM analysis_results GROUP BY result_key)"
                              " ORDER BY result_id")
        saved = [as_result(compare(conn, settings), saved_at, number)
                 for number, settings, saved_at in workspace.list_comparisons(config["workspace"])
                 if not {settings["x"], settings["y"]} & set(config["insufficient"])]
        links = conn.execute(
            "SELECT result_id, source_id FROM analysis_result_sources ORDER BY source_id"
        ).fetchall()
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not read the research database: {error}") from error
    finally:
        conn.close()

    for result in results:
        text = result.pop("series_json")
        result["series"] = json.loads(text) if text else None
        result["source_ids"] = [s for r, s in links if r == result["result_id"]]
        reason = config["insufficient"].get(result["result_key"])
        if reason:  # do not send a conclusion we cannot stand behind
            result.update(insufficient=reason, value=None, series=None, finding=None)
    for code in set(more) & set(config["insufficient"]):
        more[code] = {"stations": [], "rows": [], "overall": []}
    return {
        "stations": stations, "observations": observations, "basin_monthly": basin,
        "gauges": gauges, "monthly_discharge": discharge,
        "more": more, "cleaning": cleaning, "basin_years": basin_years,
        "periods": periods, "sources": sources, "results": results + saved,
        "insufficient": config["insufficient"],
        "measures": {code: name for code, (name, *_) in MEASURES.items()
                     if code not in config["insufficient"]},
        "notes": workspace.list_notes(config["workspace"]), "note_kinds": workspace.NOTE_KINDS,
        "boundary": json.loads(config["basin_boundary"].read_text(encoding="utf-8")),
    }


def ask_agent(config, question):
    """Send one question to the existing AI agent and return plain data."""
    hidden = {"monthly_water_level"} if "LEVEL" in config["insufficient"] else set()
    tables = [t for t in AGENT_TABLES if t not in hidden]
    result = answer_question(question, db_path=config["database"], tables=tables)
    rows = [] if result.data is None else json.loads(
        result.data.to_json(orient="values", force_ascii=False)
    )
    return {
        "ok": result.ok, "question": question, "sql": result.sql,
        "columns": [] if result.data is None else list(result.data.columns),
        "rows": rows, "truncated": result.truncated,
        "error": result.error, "error_stage": result.error_stage,
    }


def run_comparison(config, settings):
    """Compare two measurements in the research database (read only)."""
    conn = connect(config["database"], read_only=True)
    try:
        return compare(conn, check_settings(settings, config["insufficient"]))
    finally:
        conn.close()


def handle_post(config, path, body):
    """Carry out one request from the page. Raises ValueError for bad input."""
    if path == "/api/ask":
        question = body.get("question")
        if not isinstance(question, str) or len(question) > MAX_QUESTION_LENGTH:
            raise ValueError(f"Send a question of up to {MAX_QUESTION_LENGTH} characters.")
        return ask_agent(config, question)
    if path == "/api/compare":
        return run_comparison(config, body)
    if path == "/api/save":
        settings = check_settings(body, config["insufficient"])
        return {"number": workspace.save_comparison(config["workspace"], settings)}
    if path == "/api/note":
        return {"number": workspace.add_note(config["workspace"], body.get("kind"), body.get("text"))}
    what, number = body.get("what"), body.get("number")
    if what not in ("note", "comparison") or type(number) is not int:
        raise ValueError("Say which note or comparison to hide.")
    return {"hidden": workspace.hide(config["workspace"], what, number)}


POST_PATHS = {"/api/ask", "/api/compare", "/api/save", "/api/note", "/api/hide"}


class DashboardHandler(BaseHTTPRequestHandler):
    """Answers the page's requests. `config` is set by make_server()."""

    config = None

    def _send(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status, data):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _is_local(self):
        """Refuse requests that other websites try to send through the browser."""
        port = self.server.server_address[1]
        allowed = {f"localhost:{port}", f"127.0.0.1:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in allowed and (
            origin is None or origin.removeprefix("http://") in allowed
        ):
            return True
        self._send_json(403, {"error": "Only the local dashboard may use this address."})
        return False

    def do_GET(self):
        if not self._is_local():
            return
        try:
            page_file = make_file(self.config, self.path.lstrip("/") or "index.html")
            if page_file:
                self._send(200, *page_file)
            elif self.path == "/api/dashboard":
                self._send_json(200, get_dashboard_data(self.config))
            elif self.path == "/api/map":
                if self.config["map_layers"].is_file():
                    self._send(200, self.config["map_layers"].read_bytes(), "application/json; charset=utf-8")
                else:
                    self._send_json(404, {"error": "The map layers have not been built yet."})
            elif self.path == "/report":
                page = build_report(get_dashboard_data(self.config))
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            else:
                self._send_json(404, {"error": "Not found."})
        except (DatabaseError, OSError, ValueError) as error:
            self._send_json(500, {"error": str(error)})

    def do_POST(self):
        if not self._is_local():
            return
        if self.path not in POST_PATHS:
            self._send_json(404, {"error": "Not found."})
            return
        if self.headers.get_content_type() != "application/json":
            self._send_json(415, {"error": "Send JSON."})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_REQUEST_BYTES:
                raise ValueError("The request is empty or too long.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("The request could not be read.")
            self._send_json(200, handle_post(self.config, self.path, body))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "The request could not be read."})
        except ValueError as error:
            self._send_json(400, {"error": str(error) or "The request could not be read."})
        except (DatabaseError, OSError) as error:
            self._send_json(500, {"error": str(error)})

    def log_message(self, format, *args):
        """Keep the terminal quiet; errors are shown on the page."""


def make_server(config):
    """Create the server on this computer only (127.0.0.1)."""
    handler = type("ConfiguredHandler", (DashboardHandler,), {"config": config})
    return ThreadingHTTPServer(("127.0.0.1", config["port"]), handler)


def main():
    config = load_config()
    if not config["database"].is_file():
        sys.exit("The research database does not exist yet. Build it first with:\n"
                 f'PYTHONPATH=src "{sys.executable}" -m analyst_agent.research_db')
    try:
        server = make_server(config)
    except OSError as error:
        sys.exit(f"Could not start on port {config['port']}: {error}")
    print(f"Dashboard ready: http://localhost:{config['port']}  (press Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
