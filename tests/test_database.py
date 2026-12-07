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



def test_database_records_baseline_schema_version(tmp_path):
    db = tmp_path / "test.db"

    initialize_database(db)
    initialize_database(db)

    connection = get_connection(db)
    try:
        rows = connection.execute(
            """
            SELECT version, description
            FROM schema_migrations
            ORDER BY version
            """
        ).fetchall()

        assert [row["version"] for row in rows] == [1, 2]

        assert rows[0]["description"] == (
            "Existing RetailSense database schema"
        )

        assert rows[1]["description"] == "Create suppliers table"

    finally:
        connection.close()



def test_existing_product_data_survives_reinitialization(tmp_path):
    from local_storage.database import transaction

    db = tmp_path / "test.db"
    initialize_database(db)

    with transaction(db) as connection:
        connection.execute(
            """
            INSERT INTO tenants (tenant_id, name)
            VALUES ('tenant-test', 'Test Tenant')
            """
        )
        connection.execute(
            """
            INSERT INTO stores (store_id, tenant_id, name)
            VALUES ('store-test', 'tenant-test', 'Test Store')
            """
        )
        connection.execute(
            """
            INSERT INTO products (
                product_id,
                tenant_id,
                store_id,
                name,
                selling_price_paise
            )
            VALUES (
                'product-test',
                'tenant-test',
                'store-test',
                'Test Rice',
                7500
            )
            """
        )

    initialize_database(db)

    connection = get_connection(db)
    try:
        product = connection.execute(
            """
            SELECT name, selling_price_paise
            FROM products
            WHERE product_id = 'product-test'
            """
        ).fetchone()

        assert product is not None
        assert product["name"] == "Test Rice"
        assert product["selling_price_paise"] == 7500
    finally:
        connection.close()
