"""Your own research notes and saved comparisons.

They live in their own file (workspace.sqlite), so rebuilding the research
database never loses anything you wrote. A removed item is hidden, not deleted.
"""

import sqlite3

from analyst_agent.db import DatabaseError, connect

NOTE_KINDS = ["Research question", "Hypothesis", "Note", "Decision", "Reference"]
MAX_NOTE_LENGTH = 4000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    note_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    text        TEXT NOT NULL,
    author      TEXT NOT NULL DEFAULT 'me',   -- ready for shared use later
    created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    hidden      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS comparisons (
    comparison_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    x              TEXT NOT NULL,
    y              TEXT NOT NULL,
    step           TEXT NOT NULL,
    remove_season  INTEGER NOT NULL,
    created_at     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    hidden         INTEGER NOT NULL DEFAULT 0
);
"""


def _run(path, action):
    """Open the workspace, do one thing, save and close."""
    conn = connect(path)
    try:
        conn.executescript(_SCHEMA)
        with conn:
            return action(conn)
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not use the workspace: {error}") from error
    finally:
        conn.close()


def add_note(path, kind, text):
    """Save one note. Returns its number."""
    if kind not in NOTE_KINDS:
        raise ValueError("Choose a kind of note from the list.")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_NOTE_LENGTH:
        raise ValueError(f"Write a note of up to {MAX_NOTE_LENGTH} characters.")
    return _run(path, lambda c: c.execute(
        "INSERT INTO notes (kind, text) VALUES (?, ?)", (kind, text.strip())).lastrowid)


def list_notes(path):
    """All visible notes, newest first."""
    if not path.is_file():
        return []
    rows = _run(path, lambda c: c.execute(
        "SELECT note_id, kind, text, author, created_at FROM notes WHERE hidden = 0"
        " ORDER BY note_id DESC").fetchall())
    return [dict(zip(("id", "kind", "text", "author", "created_at"), row)) for row in rows]


def save_comparison(path, settings):
    """Remember a comparison. Saving the same one twice keeps a single copy."""
    values = (settings["x"], settings["y"], settings["step"], int(settings["remove_season"]))

    def action(conn):
        found = conn.execute("SELECT comparison_id FROM comparisons WHERE x = ? AND y = ? AND step = ?"
                             " AND remove_season = ? AND hidden = 0", values).fetchone()
        return found[0] if found else conn.execute(
            "INSERT INTO comparisons (x, y, step, remove_season) VALUES (?, ?, ?, ?)", values).lastrowid

    return _run(path, action)


def list_comparisons(path):
    """All saved comparisons as (number, settings, saved at)."""
    if not path.is_file():
        return []
    rows = _run(path, lambda c: c.execute(
        "SELECT comparison_id, x, y, step, remove_season, created_at FROM comparisons"
        " WHERE hidden = 0 ORDER BY comparison_id").fetchall())
    return [(n, {"x": x, "y": y, "step": step, "remove_season": bool(season)}, at)
            for n, x, y, step, season, at in rows]


def hide(path, what, number):
    """Hide a note or a saved comparison. Returns True if it existed."""
    table, key = {"note": ("notes", "note_id"), "comparison": ("comparisons", "comparison_id")}[what]
    return _run(path, lambda c: c.execute(
        f"UPDATE {table} SET hidden = 1 WHERE {key} = ? AND hidden = 0", (number,)).rowcount) == 1
