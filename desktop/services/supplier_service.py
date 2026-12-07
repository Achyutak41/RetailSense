
from __future__ import annotations

import sqlite3
import uuid

from local_storage.database import DB_PATH, get_connection, transaction


class SupplierError(Exception):
    """Base error for supplier operations."""


class SupplierNotFoundError(SupplierError):
    """Raised when a supplier does not exist for the supplied tenant."""


def _clean_required(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required.")

    return value.strip()


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None

    cleaned = value.strip()
    return cleaned or None


def create_supplier(
    *,
    tenant_id: str,
    supplier_name: str,
    supplier_number: str,
    gstin: str | None = None,
    address: str | None = None,
    email: str | None = None,
    contact_person: str | None = None,
    db_path=DB_PATH,
) -> str:
    """
    Create a supplier for an existing tenant.

    Returns the newly created supplier ID.
    """
    tenant_id = _clean_required(tenant_id, "Tenant ID")
    supplier_name = _clean_required(supplier_name, "Supplier name")
    supplier_number = _clean_required(
        supplier_number, "Supplier number"
    )

    gstin = _clean_optional(gstin)
    address = _clean_optional(address)
    email = _clean_optional(email)
    contact_person = _clean_optional(contact_person)

    supplier_id = str(uuid.uuid4())

    with transaction(db_path) as conn:
        tenant = conn.execute(
            "SELECT 1 FROM tenants WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()

        if tenant is None:
            raise ValueError("The supplied tenant does not exist.")

        conn.execute(
            """
            INSERT INTO suppliers (
                supplier_id,
                tenant_id,
                supplier_name,
                supplier_number,
                gstin,
                address,
                email,
                contact_person
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                supplier_id,
                tenant_id,
                supplier_name,
                supplier_number,
                gstin,
                address,
                email,
                contact_person,
            ),
        )

    return supplier_id


def get_supplier(
    *,
    supplier_id: str,
    tenant_id: str,
    db_path=DB_PATH,
) -> dict | None:
    """Get one supplier belonging to the specified tenant."""
    conn = get_connection(db_path)

    try:
        row = conn.execute(
            """
            SELECT *
            FROM suppliers
            WHERE supplier_id = ?
              AND tenant_id = ?
            """,
            (supplier_id, tenant_id),
        ).fetchone()

        return dict(row) if row else None

    finally:
        conn.close()


def list_suppliers(
    *,
    tenant_id: str,
    include_inactive: bool = False,
    db_path=DB_PATH,
) -> list[dict]:
    """List suppliers belonging to a tenant."""
    conn = get_connection(db_path)

    try:
        if include_inactive:
            rows = conn.execute(
                """
                SELECT *
                FROM suppliers
                WHERE tenant_id = ?
                ORDER BY supplier_name COLLATE NOCASE
                """,
                (tenant_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT *
                FROM suppliers
                WHERE tenant_id = ?
                  AND is_active = 1
                ORDER BY supplier_name COLLATE NOCASE
                """,
                (tenant_id,),
            ).fetchall()

        return [dict(row) for row in rows]

    finally:
        conn.close()


def search_suppliers(
    *,
    tenant_id: str,
    search_text: str,
    include_inactive: bool = False,
    limit: int = 100,
    db_path=DB_PATH,
) -> list[dict]:
    """Search suppliers by name or contact number."""
    if not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("Limit must be between 1 and 500.")

    term = f"%{search_text.strip()}%"

    conn = get_connection(db_path)

    try:
        if include_inactive:
            rows = conn.execute(
                """
                SELECT *
                FROM suppliers
                WHERE tenant_id = ?
                  AND (
                      supplier_name LIKE ?
                      OR supplier_number LIKE ?
                  )
                ORDER BY supplier_name COLLATE NOCASE
                LIMIT ?
                """,
                (tenant_id, term, term, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT *
                FROM suppliers
                WHERE tenant_id = ?
                  AND is_active = 1
                  AND (
                      supplier_name LIKE ?
                      OR supplier_number LIKE ?
                  )
                ORDER BY supplier_name COLLATE NOCASE
                LIMIT ?
                """,
                (tenant_id, term, term, limit),
            ).fetchall()

        return [dict(row) for row in rows]

    finally:
        conn.close()


def update_supplier(
    *,
    supplier_id: str,
    tenant_id: str,
    supplier_name: str,
    supplier_number: str,
    gstin: str | None = None,
    address: str | None = None,
    email: str | None = None,
    contact_person: str | None = None,
    db_path=DB_PATH,
) -> str:
    """
    Update supplier details.

    Optional fields passed as None or empty strings are cleared.
    """
    supplier_name = _clean_required(supplier_name, "Supplier name")
    supplier_number = _clean_required(
        supplier_number, "Supplier number"
    )

    gstin = _clean_optional(gstin)
    address = _clean_optional(address)
    email = _clean_optional(email)
    contact_person = _clean_optional(contact_person)

    with transaction(db_path) as conn:
        supplier = conn.execute(
            """
            SELECT supplier_id
            FROM suppliers
            WHERE supplier_id = ?
              AND tenant_id = ?
            """,
            (supplier_id, tenant_id),
        ).fetchone()

        if supplier is None:
            raise SupplierNotFoundError(supplier_id)

        conn.execute(
            """
            UPDATE suppliers
            SET supplier_name = ?,
                supplier_number = ?,
                gstin = ?,
                address = ?,
                email = ?,
                contact_person = ?,
                updated_at = strftime(
                    '%Y-%m-%dT%H:%M:%fZ', 'now'
                )
            WHERE supplier_id = ?
              AND tenant_id = ?
            """,
            (
                supplier_name,
                supplier_number,
                gstin,
                address,
                email,
                contact_person,
                supplier_id,
                tenant_id,
            ),
        )

    return supplier_id


def set_supplier_active(
    *,
    supplier_id: str,
    tenant_id: str,
    is_active: bool,
    db_path=DB_PATH,
) -> None:
    """Activate or deactivate a supplier without deleting its history."""
    if not isinstance(is_active, bool):
        raise ValueError("is_active must be True or False.")

    with transaction(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE suppliers
            SET is_active = ?,
                updated_at = strftime(
                    '%Y-%m-%dT%H:%M:%fZ', 'now'
                )
            WHERE supplier_id = ?
              AND tenant_id = ?
            """,
            (int(is_active), supplier_id, tenant_id),
        )

        if cursor.rowcount == 0:
            raise SupplierNotFoundError(supplier_id)
