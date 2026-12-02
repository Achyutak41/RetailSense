
import pytest

from local_storage.database import initialize_database
from local_storage.identity import create_tenant_and_store

from desktop.services.product_service import (
    create_product,
    update_product,
    get_product,
    DuplicateBarcodeError,
)


@pytest.fixture
def setup_database(tmp_path):

    db = tmp_path / "retailsense_test.db"

    initialize_database(db)

    tenant_id, store_id = create_tenant_and_store(
        "Test Business",
        "Test Store",
        db,
    )

    return db, tenant_id, store_id


def test_update_product(setup_database):

    db, tenant, store = setup_database

    product_id = create_product(
        tenant_id=tenant,
        store_id=store,
        name="Rice",
        barcode="10001",
        selling_price_paise=5000,
        opening_stock=20,
        db_path=db,
    )

    update_product(
        product_id=product_id,
        name="Premium Rice",
        barcode="10001",
        sku="RICE001",
        selling_price_paise=6000,
        purchase_price_paise=4500,
        tax_rate_basis_points=500,
        db_path=db,
    )

    product = get_product(product_id, db)

    assert product["name"] == "Premium Rice"
    assert product["selling_price_paise"] == 6000
    assert product["purchase_price_paise"] == 4500
    assert product["quantity_on_hand"] == 20


def test_duplicate_barcode_update_rejected(setup_database):

    db, tenant, store = setup_database

    first = create_product(
        tenant_id=tenant,
        store_id=store,
        name="Product A",
        barcode="111",
        selling_price_paise=1000,
        db_path=db,
    )

    create_product(
        tenant_id=tenant,
        store_id=store,
        name="Product B",
        barcode="222",
        selling_price_paise=2000,
        db_path=db,
    )

    with pytest.raises(DuplicateBarcodeError):

        update_product(
            product_id=first,
            name="Product A",
            barcode="222",
            sku=None,
            selling_price_paise=1000,
            purchase_price_paise=500,
            tax_rate_basis_points=0,
            db_path=db,
        )
