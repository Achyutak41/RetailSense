import sqlite3
from local_storage.database import initialize_database, get_connection


def test_database_schema_initializes(tmp_path):
    db = tmp_path / "test.db"
    initialize_database(db)
    connection = get_connection(db)
    try:
        names = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"tenants", "stores", "products", "sales", "payments", "sync_outbox"} <= names
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        connection.close()


def test_money_is_integer_paise(tmp_path):
    db = tmp_path / "test.db"
    initialize_database(db)
    connection = get_connection(db)
    try:
        columns = {
            row["name"]: row["type"]
            for row in connection.execute("PRAGMA table_info(products)")
        }
        assert columns["selling_price_paise"].upper() == "INTEGER"
    finally:
        connection.close()
