from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QTabWidget,
)

from desktop.ui.stock_registration import StockRegistration
from desktop.ui.products import ProductManagement


class StockRegistrationWorkspace(QWidget):
    """
    Unified stock workspace.

    Stock Import handles WhatsApp/CSV extraction and review.
    Product Catalogue reuses the existing SQLite product-management logic.
    """

    def __init__(
        self,
        tenant_id: str,
        store_id: str,
        parent=None,
    ):
        super().__init__(parent)

        self.tenant_id = tenant_id
        self.store_id = store_id

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tabs = QTabWidget()

        # Existing stock import and preview.
        self.import_page = StockRegistration(
            tenant_id=tenant_id,
            store_id=store_id,
        )

        # Reuse the existing product CRUD and SQLite database.
        self.catalogue_page = ProductManagement(
            tenant_id=tenant_id,
            store_id=store_id,
        )

        self.tabs.addTab(
            self.import_page,
            "Stock Import",
        )

        self.tabs.addTab(
            self.catalogue_page,
            "Product Catalogue",
        )

        layout.addWidget(self.tabs)