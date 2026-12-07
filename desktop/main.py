
import sys

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QInputDialog,
    QTabWidget,
)

from local_storage.database import (
    initialize_database,
    get_connection,
)

from local_storage.identity import create_tenant_and_store

from desktop.ui.products import ProductManagement
from desktop.ui.billing import BillingScreen
from desktop.ui.stock_registration import StockRegistration
from desktop.ui.suppliers import SupplierManagement


class RetailSenseWindow(QMainWindow):

    def __init__(self, tenant_id, store_id):
        super().__init__()

        self.setWindowTitle("RetailSense — POS")
        self.resize(1450, 900)

        self.tabs = QTabWidget()

        self.products_page = ProductManagement(
            tenant_id=tenant_id,
            store_id=store_id,
        )

        self.billing_page = BillingScreen(
            tenant_id=tenant_id,
            store_id=store_id,
        )

        self.stock_registration_page = StockRegistration(
            tenant_id=tenant_id,
            store_id=store_id,
        )

        self.suppliers_page = SupplierManagement(
            tenant_id=tenant_id,
        )

        self.tabs.addTab(self.products_page, "Products")
        self.tabs.addTab(self.billing_page, "Customer Billing")
        self.tabs.addTab(
            self.stock_registration_page,
            "Stock Registration",
        )
        self.tabs.addTab(self.suppliers_page, "Suppliers")

        self.setCentralWidget(self.tabs)


def get_active_store(parent=None):

    connection = get_connection()

    try:
        store = connection.execute(
            """
            SELECT store_id, tenant_id
            FROM stores
            ORDER BY created_at
            LIMIT 1
            """
        ).fetchone()

    finally:
        connection.close()

    if store:
        return store["tenant_id"], store["store_id"]

    tenant_name, accepted = QInputDialog.getText(
        parent,
        "RetailSense Setup",
        "Enter your business name:",
    )

    if not accepted or not tenant_name.strip():
        return None

    store_name, accepted = QInputDialog.getText(
        parent,
        "RetailSense Setup",
        "Enter your store name:",
    )

    if not accepted or not store_name.strip():
        return None

    return create_tenant_and_store(
        tenant_name,
        store_name,
    )


def main():

    app = QApplication(sys.argv)
    app.setApplicationName("RetailSense")

    initialize_database()

    identity = get_active_store()

    if identity is None:
        return 0

    tenant_id, store_id = identity

    window = RetailSenseWindow(
        tenant_id=tenant_id,
        store_id=store_id,
    )

    window.show()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
