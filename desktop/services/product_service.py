from __future__ import annotations

import uuid
from local_storage.database import transaction, get_connection, DB_PATH

class ProductError(Exception):
    """Base error for product and inventory operations."""

class DuplicateBarcodeError(ProductError):
    pass

class ProductNotFoundError(ProductError):
    pass

class InsufficientStockError(ProductError):
    pass


def create_product(
    *, tenant_id: str, store_id: str, name: str, selling_price_paise: int,
    barcode: str | None = None, sku: str | None = None,
    purchase_price_paise: int = 0, tax_rate_basis_points: int = 0,
    opening_stock: float = 0, reorder_level: float = 0, db_path=DB_PATH,
) -> str:
    name = name.strip()
    barcode = barcode.strip() if barcode else None
    sku = sku.strip() if sku else None

    if not name:
        raise ValueError("Product name is required.")
    if not isinstance(selling_price_paise, int) or selling_price_paise < 0:
        raise ValueError("Selling price must be a non-negative integer in paise.")
    if not isinstance(purchase_price_paise, int) or purchase_price_paise < 0:
        raise ValueError("Purchase price must be a non-negative integer in paise.")
    if not isinstance(tax_rate_basis_points, int) or tax_rate_basis_points < 0:
        raise ValueError("Tax rate must be a non-negative integer in basis points.")
    if opening_stock < 0 or reorder_level < 0:
        raise ValueError("Stock and reorder level cannot be negative.")

    product_id = str(uuid.uuid4())
    try:
        with transaction(db_path) as conn:
            store = conn.execute(
                "SELECT 1 FROM stores WHERE store_id=? AND tenant_id=?",
                (store_id, tenant_id),
            ).fetchone()
            if store is None:
                raise ValueError("Store does not belong to the supplied tenant.")

            conn.execute(
                """INSERT INTO products
                (product_id, tenant_id, store_id, barcode, sku, name, selling_price_paise,
                 purchase_price_paise, tax_rate_basis_points)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (product_id, tenant_id, store_id, barcode, sku, name,
                 selling_price_paise, purchase_price_paise, tax_rate_basis_points),
            )
            conn.execute(
                "INSERT INTO inventory (product_id, quantity_on_hand, reorder_level) VALUES (?, ?, ?)",
                (product_id, opening_stock, reorder_level),
            )
            if opening_stock:
                conn.execute(
                    """INSERT INTO inventory_movements
                    (movement_id, product_id, store_id, movement_type, quantity_delta,
                     reference_type, reference_id)
                    VALUES (?, ?, ?, 'opening_stock', ?, 'product', ?)""",
                    (str(uuid.uuid4()), product_id, store_id, opening_stock, product_id),
                )
    except Exception as exc:
        # Translate only SQLite uniqueness violations; preserve all other failures.
        import sqlite3
        if isinstance(exc, sqlite3.IntegrityError) and "UNIQUE constraint failed: products.store_id, products.barcode" in str(exc):
            raise DuplicateBarcodeError(f"Barcode '{barcode}' is already assigned in this store.") from exc
        if isinstance(exc, sqlite3.IntegrityError) and "UNIQUE constraint failed: products.store_id, products.sku" in str(exc):
            raise ProductError(f"SKU '{sku}' is already assigned in this store.") from exc
        raise
    return product_id


def get_product(product_id: str, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """SELECT p.*, i.quantity_on_hand, i.reorder_level
            FROM products p JOIN inventory i ON i.product_id=p.product_id
            WHERE p.product_id=?""",
            (product_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def find_product_by_barcode(store_id: str, barcode: str, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """SELECT p.*, i.quantity_on_hand, i.reorder_level
            FROM products p JOIN inventory i ON i.product_id=p.product_id
            WHERE p.store_id=? AND p.barcode=? AND p.is_active=1""",
            (store_id, barcode.strip()),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def search_products(store_id: str, search_text: str = "", limit: int = 100, db_path=DB_PATH):
    if limit < 1 or limit > 500:
        raise ValueError("Limit must be between 1 and 500.")
    term = f"%{search_text.strip()}%"
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """SELECT p.*, i.quantity_on_hand, i.reorder_level
            FROM products p JOIN inventory i ON i.product_id=p.product_id
            WHERE p.store_id=? AND p.is_active=1
              AND (p.name LIKE ? OR COALESCE(p.barcode,'') LIKE ? OR COALESCE(p.sku,'') LIKE ?)
            ORDER BY p.name COLLATE NOCASE LIMIT ?""",
            (store_id, term, term, term, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def adjust_stock(
    *, product_id: str, quantity_delta: float, reason: str,
    actor_id: str | None = None, db_path=DB_PATH,
) -> float:
    if quantity_delta == 0:
        raise ValueError("Stock adjustment cannot be zero.")
    if not reason.strip():
        raise ValueError("A reason is required for stock adjustments.")

    with transaction(db_path) as conn:
        row = conn.execute(
            """SELECT p.store_id, p.tenant_id, i.quantity_on_hand
            FROM products p JOIN inventory i ON i.product_id=p.product_id
            WHERE p.product_id=? AND p.is_active=1""",
            (product_id,),
        ).fetchone()
        if row is None:
            raise ProductNotFoundError(product_id)

        new_quantity = row["quantity_on_hand"] + quantity_delta
        if new_quantity < 0:
            raise InsufficientStockError("Adjustment would make stock negative.")

        conn.execute(
            """UPDATE inventory SET quantity_on_hand=?,
            updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE product_id=?""",
            (new_quantity, product_id),
        )
        movement_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO inventory_movements
            (movement_id, product_id, store_id, movement_type, quantity_delta,
             reference_type, reference_id)
            VALUES (?, ?, ?, 'manual_adjustment', ?, 'adjustment', ?)""",
            (movement_id, product_id, row["store_id"], quantity_delta, reason.strip()),
        )
        conn.execute(
            """INSERT INTO audit_log
            (audit_id, tenant_id, store_id, actor_id, action, entity_type, entity_id, details_json)
            VALUES (?, ?, ?, ?, 'stock_adjusted', 'product', ?, ?)""",
            (str(uuid.uuid4()), row["tenant_id"], row["store_id"], actor_id,
             product_id, __import__("json").dumps(
                 {"quantity_delta": quantity_delta, "new_quantity": new_quantity, "reason": reason.strip()}
             )),
        )
    return new_quantity


def get_inventory_history(product_id: str, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """SELECT movement_id, movement_type, quantity_delta, reference_type,
            reference_id, created_at FROM inventory_movements
            WHERE product_id=? ORDER BY created_at, movement_id""",
            (product_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def update_product(
    *,
    product_id: str,
    name: str,
    barcode: str | None,
    sku: str | None,
    selling_price_paise: int,
    purchase_price_paise: int,
    tax_rate_basis_points: int,
    db_path=DB_PATH,
):
    import json
    import sqlite3

    name = name.strip()
    barcode = barcode.strip() if barcode else None
    sku = sku.strip() if sku else None

    if not name:
        raise ValueError("Product name is required.")

    if selling_price_paise < 0 or purchase_price_paise < 0:
        raise ValueError("Prices cannot be negative.")

    if tax_rate_basis_points < 0:
        raise ValueError("Tax rate cannot be negative.")

    try:
        with transaction(db_path) as conn:

            product = conn.execute(
                """
                SELECT tenant_id, store_id
                FROM products
                WHERE product_id = ? AND is_active = 1
                """,
                (product_id,),
            ).fetchone()

            if product is None:
                raise ProductNotFoundError(product_id)

            conn.execute(
                """
                UPDATE products
                SET name = ?,
                    barcode = ?,
                    sku = ?,
                    selling_price_paise = ?,
                    purchase_price_paise = ?,
                    tax_rate_basis_points = ?,
                    updated_at = strftime(
                        '%Y-%m-%dT%H:%M:%fZ','now'
                    )
                WHERE product_id = ?
                """,
                (
                    name,
                    barcode,
                    sku,
                    selling_price_paise,
                    purchase_price_paise,
                    tax_rate_basis_points,
                    product_id,
                ),
            )

            conn.execute(
                """
                INSERT INTO audit_log (
                    audit_id,
                    tenant_id,
                    store_id,
                    action,
                    entity_type,
                    entity_id,
                    details_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    product["tenant_id"],
                    product["store_id"],
                    "product_updated",
                    "product",
                    product_id,
                    json.dumps({
                        "name": name,
                        "barcode": barcode,
                        "sku": sku,
                    }),
                ),
            )

    except sqlite3.IntegrityError as exc:
        if "products.store_id, products.barcode" in str(exc):
            raise DuplicateBarcodeError(
                f"Barcode {barcode} is already assigned."
            ) from exc

        if "products.store_id, products.sku" in str(exc):
            raise ProductError(
                f"SKU {sku} is already assigned."
            ) from exc

        raise

    return product_id
