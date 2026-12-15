"""Tests for analyst_agent.db (SQLite data layer).

Each test gets its own throwaway database, so tests never affect each other
or any real data.
"""

import sqlite3

import pandas as pd
import pytest

from analyst_agent.db import (
    DatabaseError,
    PRACTICE_DATA_DIR,
    build_practice_database,
    connect,
    create_tables,
    get_schema_text,
    load_csv,
    run_read_only_query,
)

# A tiny valid data set, written to temporary CSV files by the fixture below.
CUSTOMERS_CSV = "customer_id,name,city,signup_date\n1,Ann,Taipei,2025-01-01\n2,Bob,Tainan,2025-02-01\n"
PRODUCTS_CSV = "product_id,name,category,unit_price\n1,Pen,Stationery,10.5\n2,Lamp,Home,300\n"
ORDERS_CSV = (
    "order_id,customer_id,product_id,quantity,order_date\n"
    "1,1,1,3,2025-03-01\n2,1,2,1,2025-03-02\n3,2,1,5,2025-03-03\n"
)


@pytest.fixture
def csv_dir(tmp_path):
    """A temporary folder holding small, valid customers/products/orders CSVs."""
    (tmp_path / "customers.csv").write_text(CUSTOMERS_CSV)
    (tmp_path / "products.csv").write_text(PRODUCTS_CSV)
    (tmp_path / "orders.csv").write_text(ORDERS_CSV)
    return tmp_path


@pytest.fixture
def db_path(tmp_path, csv_dir):
    """A temporary database already built from the small CSVs."""
    path = tmp_path / "test.db"
    build_practice_database(path, csv_dir)
    return path


@pytest.fixture
def empty_conn(tmp_path):
    """An open connection to a brand-new database with tables but no rows."""
    conn = connect(tmp_path / "empty.db")
    create_tables(conn)
    yield conn
    conn.close()


def table_names(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {row[0] for row in rows}


# --- Creating the database ------------------------------------------------

def test_create_tables_makes_the_three_tables(empty_conn):
    assert table_names(empty_conn) == {"customers", "products", "orders"}


def test_create_tables_can_be_repeated_safely(empty_conn):
    create_tables(empty_conn)  # second time must not fail
    assert table_names(empty_conn) == {"customers", "products", "orders"}


def test_foreign_keys_are_switched_on(empty_conn):
    assert empty_conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_cannot_open_database_in_a_missing_folder(tmp_path):
    with pytest.raises(DatabaseError, match="Cannot open database"):
        connect(tmp_path / "no_such_folder" / "x.db")


# --- Inserting records ----------------------------------------------------

def test_load_csv_inserts_rows(empty_conn, csv_dir):
    added = load_csv(empty_conn, "customers", csv_dir / "customers.csv")

    assert added == 2
    assert empty_conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 2


def test_build_loads_all_three_tables(db_path):
    conn = connect(db_path, read_only=True)
    counts = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("customers", "products", "orders")]
    conn.close()
    assert counts == [2, 2, 3]


def test_build_refuses_to_overwrite_existing_data(db_path, csv_dir):
    with pytest.raises(DatabaseError, match="already contains data"):
        build_practice_database(db_path, csv_dir)


def test_build_with_reset_rebuilds_cleanly(db_path, csv_dir):
    counts = build_practice_database(db_path, csv_dir, reset=True)
    assert counts == {"customers": 2, "products": 2, "orders": 3}


# --- Rules that protect the data -----------------------------------------

def test_order_for_unknown_customer_is_rejected(empty_conn, csv_dir, tmp_path):
    load_csv(empty_conn, "customers", csv_dir / "customers.csv")
    load_csv(empty_conn, "products", csv_dir / "products.csv")
    bad = tmp_path / "bad_orders.csv"
    bad.write_text("order_id,customer_id,product_id,quantity,order_date\n9,99,1,1,2025-01-01\n")

    with pytest.raises(DatabaseError, match="FOREIGN KEY"):
        load_csv(empty_conn, "orders", bad)


def test_negative_quantity_is_rejected(empty_conn, csv_dir, tmp_path):
    load_csv(empty_conn, "customers", csv_dir / "customers.csv")
    load_csv(empty_conn, "products", csv_dir / "products.csv")
    bad = tmp_path / "bad_orders.csv"
    bad.write_text("order_id,customer_id,product_id,quantity,order_date\n9,1,1,-5,2025-01-01\n")

    with pytest.raises(DatabaseError, match="CHECK constraint"):
        load_csv(empty_conn, "orders", bad)


def test_duplicate_primary_key_is_rejected(empty_conn, csv_dir):
    load_csv(empty_conn, "customers", csv_dir / "customers.csv")

    with pytest.raises(DatabaseError, match="UNIQUE constraint"):
        load_csv(empty_conn, "customers", csv_dir / "customers.csv")  # same IDs again


def test_empty_required_value_is_rejected(empty_conn, tmp_path):
    bad = tmp_path / "bad_customers.csv"
    bad.write_text("customer_id,name,city,signup_date\n1,Ann,,2025-01-01\n")  # city is blank

    with pytest.raises(DatabaseError, match="NOT NULL"):
        load_csv(empty_conn, "customers", bad)


def test_one_bad_row_means_no_rows_from_that_file_are_kept(empty_conn, tmp_path):
    bad = tmp_path / "mixed.csv"
    bad.write_text("customer_id,name,city,signup_date\n1,Ann,Taipei,2025-01-01\n1,Bob,Tainan,2025-01-02\n")

    with pytest.raises(DatabaseError):
        load_csv(empty_conn, "customers", bad)
    assert empty_conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0


# --- Problems with CSV files ---------------------------------------------

def test_missing_csv_file_gives_clear_error(empty_conn, tmp_path):
    with pytest.raises(DatabaseError, match="not found"):
        load_csv(empty_conn, "customers", tmp_path / "nope.csv")


def test_csv_with_wrong_columns_gives_clear_error(empty_conn, tmp_path):
    bad = tmp_path / "wrong.csv"
    bad.write_text("id,full_name\n1,Ann\n")

    with pytest.raises(DatabaseError, match="wrong columns"):
        load_csv(empty_conn, "customers", bad)


def test_unknown_table_name_is_rejected(empty_conn, csv_dir):
    with pytest.raises(DatabaseError, match="Unknown table"):
        load_csv(empty_conn, "customers; DROP TABLE orders", csv_dir / "customers.csv")


def test_build_checks_csvs_before_creating_anything(tmp_path, csv_dir):
    (csv_dir / "orders.csv").unlink()  # remove one of the three files
    new_db = tmp_path / "never_created.db"

    with pytest.raises(DatabaseError, match="not found"):
        build_practice_database(new_db, csv_dir)
    assert not new_db.exists()


# --- Reading records (read-only queries) ---------------------------------

def test_query_returns_a_pandas_table(db_path):
    result = run_read_only_query(db_path, "SELECT name, city FROM customers ORDER BY customer_id")

    assert isinstance(result, pd.DataFrame)
    assert list(result.columns) == ["name", "city"]
    assert result["name"].tolist() == ["Ann", "Bob"]


def test_query_can_join_tables_and_calculate(db_path):
    sql = """
        SELECT c.name, SUM(o.quantity * p.unit_price) AS total
        FROM orders o
        JOIN customers c ON c.customer_id = o.customer_id
        JOIN products p ON p.product_id = o.product_id
        GROUP BY c.name ORDER BY c.name
    """
    result = run_read_only_query(db_path, sql)

    assert result["name"].tolist() == ["Ann", "Bob"]
    assert result["total"].tolist() == [331.5, 52.5]  # Ann: 3*10.5 + 300, Bob: 5*10.5


def test_query_accepts_safe_parameters(db_path):
    result = run_read_only_query(db_path, "SELECT name FROM customers WHERE city = ?", ("Tainan",))
    assert result["name"].tolist() == ["Bob"]


def test_query_respects_max_rows(db_path):
    result = run_read_only_query(db_path, "SELECT * FROM orders", max_rows=2)
    assert len(result) == 2


def test_with_clause_queries_are_allowed(db_path):
    result = run_read_only_query(db_path, "WITH c AS (SELECT * FROM customers) SELECT COUNT(*) AS n FROM c")
    assert result["n"].tolist() == [2]


# --- Read-only protection -------------------------------------------------

DANGEROUS_SQL = [
    "DROP TABLE customers",
    "DELETE FROM orders",
    "INSERT INTO customers VALUES (9, 'Eve', 'Taipei', '2025-01-01')",
    "UPDATE customers SET city = 'Hacked'",
    "CREATE TABLE extra (a INTEGER)",
    "ATTACH DATABASE ':memory:' AS other",
    "PRAGMA query_only = OFF",
    "WITH x AS (SELECT 1) DELETE FROM orders",
    "SELECT 1; DROP TABLE customers",
]


@pytest.mark.parametrize("dangerous", DANGEROUS_SQL)
def test_dangerous_sql_is_refused_and_data_is_untouched(db_path, dangerous):
    with pytest.raises(DatabaseError):
        run_read_only_query(db_path, dangerous)

    # Look at the database with a separate, normal connection: nothing changed.
    check = sqlite3.connect(db_path)
    assert check.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 2
    assert check.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3
    assert check.execute("SELECT city FROM customers WHERE customer_id = 1").fetchone()[0] == "Taipei"
    check.close()


def test_blocked_query_message_is_friendly(db_path):
    with pytest.raises(DatabaseError, match="Only read-only SELECT"):
        run_read_only_query(db_path, "DELETE FROM orders")


def test_read_only_connection_does_not_create_a_missing_database(tmp_path):
    missing = tmp_path / "ghost.db"

    with pytest.raises(DatabaseError):
        run_read_only_query(missing, "SELECT 1")
    assert not missing.exists()


def test_bad_sql_gives_clear_error(db_path):
    with pytest.raises(DatabaseError, match="could not be run"):
        run_read_only_query(db_path, "SELECT * FROM table_that_does_not_exist")


def test_empty_sql_is_rejected(db_path):
    with pytest.raises(DatabaseError, match="must not be empty"):
        run_read_only_query(db_path, "   ")


# --- Schema text for Qwen -------------------------------------------------

def test_schema_text_describes_every_table(db_path):
    schema = get_schema_text(db_path)

    for name in ("customers", "products", "orders"):
        assert f"CREATE TABLE {name}" in schema
    assert "REFERENCES" in schema


# --- The real practice data we ship with the project ----------------------

def test_shipped_practice_csvs_load_and_link_correctly(tmp_path):
    path = tmp_path / "practice.db"

    counts = build_practice_database(path, PRACTICE_DATA_DIR)

    assert counts == {"customers": 8, "products": 8, "orders": 30}
    # Every order must point at a real customer and a real product.
    orphans = run_read_only_query(path, """
        SELECT COUNT(*) AS n FROM orders o
        LEFT JOIN customers c ON c.customer_id = o.customer_id
        LEFT JOIN products p ON p.product_id = o.product_id
        WHERE c.customer_id IS NULL OR p.product_id IS NULL
    """)
    assert orphans["n"].tolist() == [0]
