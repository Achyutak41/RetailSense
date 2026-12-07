
import uuid

import pytest

from local_storage.database import initialize_database, transaction
from desktop.services.supplier_service import (
    SupplierNotFoundError,
    create_supplier,
    get_supplier,
    list_suppliers,
    search_suppliers,
    update_supplier,
    set_supplier_active,
)


@pytest.fixture
def supplier_database(tmp_path):
    db = tmp_path / "supplier_service_test.db"
    initialize_database(db)

    tenant_id = str(uuid.uuid4())

    with transaction(db) as conn:
        conn.execute(
            """
            INSERT INTO tenants (tenant_id, name)
            VALUES (?, ?)
            """,
            (tenant_id, "Test Supermarket"),
        )

    return db, tenant_id


def test_create_and_get_supplier(supplier_database):
    db, tenant_id = supplier_database

    supplier_id = create_supplier(
        tenant_id=tenant_id,
        supplier_name="ABC Distributors",
        supplier_number="09876543210",
        db_path=db,
    )

    supplier = get_supplier(
        supplier_id=supplier_id,
        tenant_id=tenant_id,
        db_path=db,
    )

    assert supplier is not None
    assert supplier["supplier_name"] == "ABC Distributors"
    assert supplier["supplier_number"] == "09876543210"
    assert supplier["gstin"] is None
    assert supplier["is_active"] == 1


def test_create_supplier_with_optional_details(supplier_database):
    db, tenant_id = supplier_database

    supplier_id = create_supplier(
        tenant_id=tenant_id,
        supplier_name="XYZ Wholesale",
        supplier_number="9876543210",
        gstin="33ABCDE1234F1Z5",
        address="Thanjavur",
        email="xyz@example.com",
        contact_person="Ravi",
        db_path=db,
    )

    supplier = get_supplier(
        supplier_id=supplier_id,
        tenant_id=tenant_id,
        db_path=db,
    )

    assert supplier["gstin"] == "33ABCDE1234F1Z5"
    assert supplier["address"] == "Thanjavur"
    assert supplier["email"] == "xyz@example.com"
    assert supplier["contact_person"] == "Ravi"


def test_supplier_name_and_number_are_required(supplier_database):
    db, tenant_id = supplier_database

    with pytest.raises(ValueError, match="Supplier name is required"):
        create_supplier(
            tenant_id=tenant_id,
            supplier_name=" ",
            supplier_number="9876543210",
            db_path=db,
        )

    with pytest.raises(ValueError, match="Supplier number is required"):
        create_supplier(
            tenant_id=tenant_id,
            supplier_name="ABC Distributors",
            supplier_number=" ",
            db_path=db,
        )


def test_list_and_search_suppliers(supplier_database):
    db, tenant_id = supplier_database

    create_supplier(
        tenant_id=tenant_id,
        supplier_name="ABC Distributors",
        supplier_number="9876500001",
        db_path=db,
    )

    create_supplier(
        tenant_id=tenant_id,
        supplier_name="XYZ Wholesale",
        supplier_number="9876500002",
        db_path=db,
    )

    suppliers = list_suppliers(
        tenant_id=tenant_id,
        db_path=db,
    )

    assert len(suppliers) == 2

    results = search_suppliers(
        tenant_id=tenant_id,
        search_text="ABC",
        db_path=db,
    )

    assert len(results) == 1
    assert results[0]["supplier_name"] == "ABC Distributors"

    results = search_suppliers(
        tenant_id=tenant_id,
        search_text="9876500002",
        db_path=db,
    )

    assert len(results) == 1
    assert results[0]["supplier_name"] == "XYZ Wholesale"


def test_update_supplier(supplier_database):
    db, tenant_id = supplier_database

    supplier_id = create_supplier(
        tenant_id=tenant_id,
        supplier_name="ABC Distributors",
        supplier_number="9876500001",
        db_path=db,
    )

    update_supplier(
        supplier_id=supplier_id,
        tenant_id=tenant_id,
        supplier_name="ABC Distributors Updated",
        supplier_number="9876500099",
        gstin="33ABCDE1234F1Z5",
        address="New Address",
        db_path=db,
    )

    supplier = get_supplier(
        supplier_id=supplier_id,
        tenant_id=tenant_id,
        db_path=db,
    )

    assert supplier["supplier_name"] == "ABC Distributors Updated"
    assert supplier["supplier_number"] == "9876500099"
    assert supplier["gstin"] == "33ABCDE1234F1Z5"
    assert supplier["address"] == "New Address"


def test_deactivate_and_reactivate_supplier(supplier_database):
    db, tenant_id = supplier_database

    supplier_id = create_supplier(
        tenant_id=tenant_id,
        supplier_name="ABC Distributors",
        supplier_number="9876500001",
        db_path=db,
    )

    set_supplier_active(
        supplier_id=supplier_id,
        tenant_id=tenant_id,
        is_active=False,
        db_path=db,
    )

    assert list_suppliers(
        tenant_id=tenant_id,
        db_path=db,
    ) == []

    assert len(
        list_suppliers(
            tenant_id=tenant_id,
            include_inactive=True,
            db_path=db,
        )
    ) == 1

    set_supplier_active(
        supplier_id=supplier_id,
        tenant_id=tenant_id,
        is_active=True,
        db_path=db,
    )

    assert len(
        list_suppliers(
            tenant_id=tenant_id,
            db_path=db,
        )
    ) == 1


def test_supplier_cannot_be_accessed_from_another_tenant(
    supplier_database,
):
    db, tenant_id = supplier_database

    supplier_id = create_supplier(
        tenant_id=tenant_id,
        supplier_name="ABC Distributors",
        supplier_number="9876500001",
        db_path=db,
    )

    another_tenant_id = str(uuid.uuid4())

    with transaction(db) as conn:
        conn.execute(
            """
            INSERT INTO tenants (tenant_id, name)
            VALUES (?, ?)
            """,
            (another_tenant_id, "Another Tenant"),
        )

    supplier = get_supplier(
        supplier_id=supplier_id,
        tenant_id=another_tenant_id,
        db_path=db,
    )

    assert supplier is None

    with pytest.raises(SupplierNotFoundError):
        update_supplier(
            supplier_id=supplier_id,
            tenant_id=another_tenant_id,
            supplier_name="Unauthorized Update",
            supplier_number="1234567890",
            db_path=db,
        )
