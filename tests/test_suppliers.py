
import sqlite3
import uuid

import pytest

from local_storage.database import (
    initialize_database,
    get_connection,
    transaction,
)


def create_test_tenant(db):
    tenant_id = str(uuid.uuid4())

    with transaction(db) as connection:
        connection.execute(
            """
            INSERT INTO tenants (tenant_id, name)
            VALUES (?, ?)
            """,
            (tenant_id, "Test Supermarket"),
        )

    return tenant_id


def test_supplier_table_is_created(tmp_path):
    db = tmp_path / "test.db"

    initialize_database(db)

    connection = get_connection(db)
    try:
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(suppliers)"
            )
        }

        expected_columns = {
            "supplier_id",
            "tenant_id",
            "supplier_name",
            "supplier_number",
            "gstin",
            "address",
            "email",
            "contact_person",
            "is_active",
            "created_at",
            "updated_at",
        }

        assert expected_columns <= columns

        version = connection.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0]

        assert version == 2
    finally:
        connection.close()


def test_supplier_can_be_created_with_mandatory_fields(tmp_path):
    db = tmp_path / "test.db"

    initialize_database(db)
    tenant_id = create_test_tenant(db)

    supplier_id = str(uuid.uuid4())

    with transaction(db) as connection:
        connection.execute(
            """
            INSERT INTO suppliers (
                supplier_id,
                tenant_id,
                supplier_name,
                supplier_number
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                supplier_id,
                tenant_id,
                "ABC Distributors",
                "09876543210",
            ),
        )

    connection = get_connection(db)
    try:
        supplier = connection.execute(
            """
            SELECT *
            FROM suppliers
            WHERE supplier_id = ?
            """,
            (supplier_id,),
        ).fetchone()

        assert supplier is not None
        assert supplier["supplier_name"] == "ABC Distributors"
        assert supplier["supplier_number"] == "09876543210"
        assert supplier["gstin"] is None
        assert supplier["email"] is None
        assert supplier["is_active"] == 1
    finally:
        connection.close()


def test_supplier_name_and_number_are_mandatory(tmp_path):
    db = tmp_path / "test.db"

    initialize_database(db)
    tenant_id = create_test_tenant(db)

    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as connection:
            connection.execute(
                """
                INSERT INTO suppliers (
                    supplier_id,
                    tenant_id,
                    supplier_name,
                    supplier_number
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    tenant_id,
                    "ABC Distributors",
                    "",
                ),
            )


def test_supplier_migration_runs_only_once(tmp_path):
    db = tmp_path / "test.db"

    initialize_database(db)
    initialize_database(db)

    connection = get_connection(db)
    try:
        version_rows = connection.execute(
            """
            SELECT version
            FROM schema_migrations
            ORDER BY version
            """
        ).fetchall()

        versions = [row["version"] for row in version_rows]

        assert versions == [1, 2]
    finally:
        connection.close()
