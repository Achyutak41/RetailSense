
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from contextlib import contextmanager
from typing import Iterator

from local_storage.migrations import apply_migrations

APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "RetailSense"
DB_PATH = APP_DIR / "retailsense.db"


def get_connection(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 15000")

    return connection


@contextmanager
def transaction(db_path: Path | str = DB_PATH) -> Iterator[sqlite3.Connection]:
    connection = get_connection(db_path)

    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(db_path: Path | str = DB_PATH) -> None:
    schema_path = Path(__file__).with_name("schema.sql")
    schema = schema_path.read_text(encoding="utf-8")

    # Create any missing baseline tables and indexes.
    connection = get_connection(db_path)

    try:
        connection.executescript(schema)
    finally:
        connection.close()

    # Apply schema-version tracking and future migrations transactionally.
    with transaction(db_path) as connection:
        apply_migrations(connection)
