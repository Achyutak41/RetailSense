from __future__ import annotations
import uuid
from local_storage.database import transaction, DB_PATH

def create_tenant_and_store(tenant_name: str, store_name: str, db_path=DB_PATH):
    """Create the initial tenant and store. Returns (tenant_id, store_id)."""
    if not tenant_name.strip() or not store_name.strip():
        raise ValueError("Tenant name and store name are required.")
    tenant_id, store_id = str(uuid.uuid4()), str(uuid.uuid4())
    with transaction(db_path) as conn:
        conn.execute(
            "INSERT INTO tenants (tenant_id, name) VALUES (?, ?)",
            (tenant_id, tenant_name.strip()),
        )
        conn.execute(
            "INSERT INTO stores (store_id, tenant_id, name) VALUES (?, ?, ?)",
            (store_id, tenant_id, store_name.strip()),
        )
    return tenant_id, store_id
