
import sys

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QInputDialog,
    QMessageBox,
)

from local_storage.database import (
    initialize_database,
    get_connection,
)

from local_storage.identity import create_tenant_and_store

from desktop.ui.products import ProductManagement


class RetailSenseWindow(QMainWindow):

    def __init__(self, tenant_id, store_id):

        super().__init__()

        self.setWindowTitle("RetailSense — POS")
        self.resize(1250, 800)

        self.products_page = ProductManagement(
            tenant_id=tenant_id,
            store_id=store_id,
        )

        self.setCentralWidget(self.products_page)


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
