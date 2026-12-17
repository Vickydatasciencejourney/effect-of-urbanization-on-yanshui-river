"""The SQLite data layer.

This module can:
  * create the practice database (tables, with rules that protect the data)
  * load CSV files into it
  * run READ-ONLY SQL questions and return the answer as a pandas table
  * describe the database layout (the "schema") as text, ready to show Qwen

Everything stays on your computer in a single database file.
"""

import re
import sqlite3
from pathlib import Path

import pandas as pd

# The project folder: this file is <project>/src/analyst_agent/db.py,
# so the project root is two folders above this file's folder.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
PRACTICE_DATA_DIR = PROJECT_ROOT / "data" / "practice"
DEFAULT_DB_PATH = PRACTICE_DATA_DIR / "practice.db"  # *.db is ignored by Git

# Never return more rows than this unless the caller asks for more.
DEFAULT_MAX_ROWS = 100

# The columns each CSV must have. This is also the ONLY list of table names the
# code will ever put into SQL text, so a table name can never be "smuggled in".
# Order matters: "parent" tables come before the tables that point at them.
TABLE_COLUMNS = {
    "customers": ["customer_id", "name", "city", "signup_date"],
    "products": ["product_id", "name", "category", "unit_price"],
    "orders": ["order_id", "customer_id", "product_id", "quantity", "order_date"],
}

# The table designs. NOT NULL = a value is required.
# CHECK = a rule the value must obey. REFERENCES = a foreign key (a link).
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS customers (
    customer_id INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    city        TEXT NOT NULL,
    signup_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    product_id INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    category   TEXT NOT NULL,
    unit_price REAL NOT NULL CHECK (unit_price >= 0)
);

CREATE TABLE IF NOT EXISTS orders (
    order_id    INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers (customer_id),
    product_id  INTEGER NOT NULL REFERENCES products (product_id),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    order_date  TEXT NOT NULL
);
"""

# The only kinds of SQL action a read-only connection may perform.
_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,     # running a SELECT
    sqlite3.SQLITE_READ,       # reading a column
    sqlite3.SQLITE_FUNCTION,   # using functions such as SUM() or COUNT()
    sqlite3.SQLITE_RECURSIVE,  # recursive queries
}


class DatabaseError(Exception):
    """Raised for any database problem, with a message a human can understand."""


def _only_allow_reading(action, arg1, arg2, db_name, source):
    """SQLite calls this before every step of a query: allow reads, deny the rest."""
    if action in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def connect(db_path, read_only=False):
    """Open the database file and return a connection.

    A read-only connection has THREE layers of protection:
      1. mode=ro        - SQLite itself refuses to write (and will not create
                          a missing file).
      2. query_only     - a second switch that blocks all changes.
      3. an "authorizer" - a checkpoint that only lets SELECT-style actions
                          through (so DROP, DELETE, INSERT, ATTACH, PRAGMA fail).
    """
    path = Path(db_path)
    try:
        if read_only:
            # A "file:" address with ?mode=ro opens the file read-only.
            conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
            conn.execute("PRAGMA query_only = ON")
        else:
            conn = sqlite3.connect(path)
        # Make SQLite enforce the REFERENCES (foreign key) links.
        conn.execute("PRAGMA foreign_keys = ON")
        if read_only:
            # Set last, because it would also block the PRAGMAs above.
            conn.set_authorizer(_only_allow_reading)
    except sqlite3.Error as error:
        raise DatabaseError(f"Cannot open database '{path}': {error}") from error
    return conn


def create_tables(conn):
    """Create the three tables if they do not exist yet (safe to repeat)."""
    try:
        conn.executescript(SCHEMA_SQL)
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not create the tables: {error}") from error


def _read_csv_rows(table, csv_path):
    """Read a CSV file, check it, and return its rows as a list of lists.

    Nothing is written to the database here; this only validates the file.
    """
    if table not in TABLE_COLUMNS:
        raise DatabaseError(f"Unknown table '{table}'.")
    path = Path(csv_path)
    if not path.is_file():
        raise DatabaseError(f"CSV file not found: {path}")

    try:
        table_data = pd.read_csv(path)
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as error:
        raise DatabaseError(f"Could not read CSV file {path.name}: {error}") from error

    # The CSV must have exactly the columns the table expects.
    expected = TABLE_COLUMNS[table]
    missing = [c for c in expected if c not in table_data.columns]
    extra = [c for c in table_data.columns if c not in expected]
    if missing or extra:
        raise DatabaseError(
            f"{path.name} has the wrong columns for '{table}'. "
            f"Missing: {missing or 'none'}. Unexpected: {extra or 'none'}."
        )

    table_data = table_data[expected]  # put the columns in the expected order
    # Turn the table into plain Python values; empty cells become None (NULL).
    return table_data.astype(object).where(table_data.notna(), None).values.tolist()


def _insert_rows(conn, table, rows):
    """Insert rows into a table. The caller is responsible for committing.

    The table name comes from our fixed list (never from user text), and the
    values go in through ? placeholders, so neither can inject SQL.
    """
    columns = TABLE_COLUMNS[table]
    placeholders = ", ".join("?" for _ in columns)
    sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"
    try:
        conn.executemany(sql, rows)
    except sqlite3.Error as error:
        # Typical causes: duplicate ID, unknown customer, negative quantity.
        raise DatabaseError(f"Could not insert rows into '{table}': {error}") from error


def load_csv(conn, table, csv_path):
    """Load one CSV file into one table. Returns how many rows were added.

    All-or-nothing: if any row breaks a rule, no row from this file is kept.
    """
    rows = _read_csv_rows(table, csv_path)
    try:
        with conn:  # commits if all went well, undoes everything on an error
            _insert_rows(conn, table, rows)
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not save rows into '{table}': {error}") from error
    return len(rows)


def build_practice_database(
    db_path=DEFAULT_DB_PATH, data_dir=PRACTICE_DATA_DIR, reset=False
):
    """Create the database and fill it from customers/products/orders CSV files.

    Returns a dictionary such as {"customers": 8, "products": 8, "orders": 30}.
    All three tables are loaded together: either everything is saved or nothing.

    If the database already holds data, this refuses (so nothing is destroyed
    by accident) unless you pass reset=True, which rebuilds the tables.
    """
    # Check every CSV file BEFORE touching the database.
    rows_by_table = {
        table: _read_csv_rows(table, Path(data_dir) / f"{table}.csv")
        for table in TABLE_COLUMNS
    }

    conn = connect(db_path)
    try:
        if reset:
            # Drop "child" tables first, because orders points at the others.
            for table in reversed(list(TABLE_COLUMNS)):
                conn.execute(f"DROP TABLE IF EXISTS {table}")
            conn.commit()
        create_tables(conn)

        for table in TABLE_COLUMNS:
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if count > 0:
                raise DatabaseError(
                    f"The database already contains data ('{table}' has {count} rows). "
                    "Use reset=True to rebuild it."
                )

        with conn:  # one all-or-nothing save for all three tables
            for table, rows in rows_by_table.items():
                _insert_rows(conn, table, rows)
        return {table: len(rows) for table, rows in rows_by_table.items()}
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not build the database: {error}") from error
    finally:
        conn.close()


def run_read_only_query(db_path, sql, params=(), max_rows=DEFAULT_MAX_ROWS):
    """Run ONE read-only SQL query and return the result as a pandas table.

    Args:
        db_path:  the database file.
        sql:      a SELECT (or WITH ... SELECT) query. Put values as ? marks.
        params:   the values for the ? marks, as a tuple.
        max_rows: return at most this many rows.

    Anything that would change the database (INSERT, UPDATE, DELETE, DROP,
    CREATE, ATTACH, PRAGMA...) is refused. So is more than one statement.
    """
    if not sql or not sql.strip():
        raise DatabaseError("The SQL query must not be empty.")
    if max_rows < 1:
        raise ValueError("max_rows must be at least 1.")

    conn = connect(db_path, read_only=True)
    try:
        cursor = conn.execute(sql, params)
        rows = cursor.fetchmany(max_rows)
        columns = [item[0] for item in cursor.description or []]
        return pd.DataFrame(rows, columns=columns)
    except sqlite3.Error as error:
        if "not authorized" in str(error):
            raise DatabaseError(
                "Only read-only SELECT queries are allowed. "
                "This query tried to change the database or use a blocked feature."
            ) from error
        raise DatabaseError(f"The query could not be run: {error}") from error
    finally:
        conn.close()


def get_schema_text(db_path, tables=None):
    """Return the CREATE TABLE statements as text.

    Pass `tables` (a list of names) to describe only those tables. A small model
    answers better when it is not shown tables it does not need.

    This is what we will later show to Qwen so it knows which tables and
    columns exist when it writes SQL.
    """
    conn = connect(db_path, read_only=True)
    try:
        cursor = conn.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        statements = {
            re.match(r"CREATE TABLE\s+[\"'`\[]?(\w+)", row[0]).group(1): row[0]
            for row in cursor.fetchall()
        }
        if tables is not None:
            unknown = set(tables) - set(statements)
            if unknown:
                raise DatabaseError(f"Unknown tables: {sorted(unknown)}")
            statements = {name: statements[name] for name in tables}
        return "\n\n".join(statements.values())
    except sqlite3.Error as error:
        raise DatabaseError(f"Could not read the schema: {error}") from error
    finally:
        conn.close()
