from __future__ import annotations

import sqlite3
from typing import NamedTuple


class Migration(NamedTuple):
    version: int
    description: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=2,
        description="Create suppliers table",
        statements=(
            """
            CREATE TABLE suppliers (
                supplier_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
                supplier_name TEXT NOT NULL
                    CHECK (length(trim(supplier_name)) > 0),
                supplier_number TEXT NOT NULL
                    CHECK (length(trim(supplier_number)) > 0),
                gstin TEXT,
                address TEXT,
                email TEXT,
                contact_person TEXT,
                is_active INTEGER NOT NULL DEFAULT 1
                    CHECK (is_active IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT (
                    strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                ),
                updated_at TEXT NOT NULL DEFAULT (
                    strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                )
            )
            """,
            """
            CREATE INDEX idx_suppliers_tenant
            ON suppliers(tenant_id)
            """,
            """
            CREATE INDEX idx_suppliers_number
            ON suppliers(tenant_id, supplier_number)
            """,
        ),
    ),
    Migration(
        version=3,
        description="Add product discount percentage",
        statements=(
            """
            ALTER TABLE products
            ADD COLUMN discount_percentage_basis_points INTEGER
            NOT NULL DEFAULT 0
            CHECK (
                discount_percentage_basis_points >= 0
                AND discount_percentage_basis_points <= 10000
            )
            """,
            """
            CREATE INDEX idx_products_store_name
            ON products(store_id, name)
            """,
        ),
    ),
)


BASELINE_VERSION = 1


def ensure_migration_table(
    connection: sqlite3.Connection,
) -> None:

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT (
                strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            )
        )
        """
    )


def get_schema_version(
    connection: sqlite3.Connection,
) -> int:

    row = connection.execute(
        "SELECT MAX(version) AS version FROM schema_migrations"
    ).fetchone()

    return (
        row["version"]
        if row and row["version"] is not None
        else 0
    )


def apply_migrations(
    connection: sqlite3.Connection,
) -> None:

    ensure_migration_table(connection)

    current_version = get_schema_version(connection)

    if current_version == 0:

        connection.execute(
            """
            INSERT INTO schema_migrations (version, description)
            VALUES (?, ?)
            """,
            (
                BASELINE_VERSION,
                "Existing RetailSense database schema",
            ),
        )

        current_version = BASELINE_VERSION

    for migration in MIGRATIONS:

        if migration.version <= current_version:
            continue

        for statement in migration.statements:
            connection.execute(statement)

        connection.execute(
            """
            INSERT INTO schema_migrations (version, description)
            VALUES (?, ?)
            """,
            (
                migration.version,
                migration.description,
            ),
        )

        current_version = migration.version