
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLineEdit, QLabel,
    QTableWidget, QTableWidgetItem,
    QDialog, QFormLayout, QDoubleSpinBox,
    QSpinBox, QMessageBox, QHeaderView,
    QAbstractItemView
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from desktop.services.product_service import (
    create_product,
    update_product,
    search_products,
    adjust_stock,
    get_inventory_history,
    DuplicateBarcodeError,
    ProductError,
)


def money_to_paise(value):
    return int(round(value * 100))


def paise_to_money(value):
    return value / 100


class ProductDialog(QDialog):

    def __init__(self, parent=None, product=None):
        super().__init__(parent)

        self.product = product

        self.setWindowTitle(
            "Edit Product" if product else "Add New Product"
        )

        self.setMinimumWidth(420)

        layout = QFormLayout(self)

        self.name_input = QLineEdit()
        self.barcode_input = QLineEdit()
        self.sku_input = QLineEdit()

        self.selling_price = QDoubleSpinBox()
        self.selling_price.setMaximum(10000000)
        self.selling_price.setDecimals(2)
        self.selling_price.setPrefix("₹ ")

        self.purchase_price = QDoubleSpinBox()
        self.purchase_price.setMaximum(10000000)
        self.purchase_price.setDecimals(2)
        self.purchase_price.setPrefix("₹ ")

        self.tax_rate = QDoubleSpinBox()
        self.tax_rate.setRange(0, 100)
        self.tax_rate.setDecimals(2)
        self.tax_rate.setSuffix(" %")

        self.opening_stock = QDoubleSpinBox()
        self.opening_stock.setRange(0, 100000000)
        self.opening_stock.setDecimals(3)

        self.reorder_level = QDoubleSpinBox()
        self.reorder_level.setRange(0, 100000000)
        self.reorder_level.setDecimals(3)

        layout.addRow("Product Name *", self.name_input)
        layout.addRow("Barcode", self.barcode_input)
        layout.addRow("SKU", self.sku_input)
        layout.addRow("Selling Price", self.selling_price)
        layout.addRow("Purchase Price", self.purchase_price)
        layout.addRow("Tax Rate", self.tax_rate)

        if product is None:
            layout.addRow("Opening Stock", self.opening_stock)
            layout.addRow("Reorder Level", self.reorder_level)

        self.save_button = QPushButton("Save Product")
        self.cancel_button = QPushButton("Cancel")

        buttons = QHBoxLayout()
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)

        layout.addRow(buttons)

        self.save_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)

        if product:
            self.load_product(product)

    def load_product(self, product):

        self.name_input.setText(product["name"])
        self.barcode_input.setText(product["barcode"] or "")
        self.sku_input.setText(product["sku"] or "")

        self.selling_price.setValue(
            paise_to_money(product["selling_price_paise"])
        )

        self.purchase_price.setValue(
            paise_to_money(product["purchase_price_paise"])
        )

        self.tax_rate.setValue(
            product["tax_rate_basis_points"] / 100
        )

    def get_data(self):

        return {
            "name": self.name_input.text().strip(),
            "barcode": self.barcode_input.text().strip() or None,
            "sku": self.sku_input.text().strip() or None,

            "selling_price_paise": money_to_paise(
                self.selling_price.value()
            ),

            "purchase_price_paise": money_to_paise(
                self.purchase_price.value()
            ),

            "tax_rate_basis_points": int(
                round(self.tax_rate.value() * 100)
            ),

            "opening_stock": self.opening_stock.value(),
            "reorder_level": self.reorder_level.value(),
        }


class ProductManagement(QWidget):

    def __init__(self, tenant_id, store_id, parent=None):

        super().__init__(parent)

        self.tenant_id = tenant_id
        self.store_id = store_id

        self.setWindowTitle("RetailSense - Product Management")

        self.setup_ui()
        self.load_products()

    def setup_ui(self):

        main_layout = QVBoxLayout(self)

        heading = QLabel("Product Management")
        heading.setStyleSheet(
            "font-size: 26px; font-weight: bold;"
        )

        subtitle = QLabel(
            "Manage products, pricing and store inventory."
        )

        main_layout.addWidget(heading)
        main_layout.addWidget(subtitle)

        # Search and action buttons

        toolbar = QHBoxLayout()

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search product, barcode or SKU..."
        )

        self.add_button = QPushButton("+ Add Product")
        self.edit_button = QPushButton("Edit")
        self.stock_button = QPushButton("Adjust Stock")
        self.history_button = QPushButton("Stock History")
        self.refresh_button = QPushButton("Refresh")

        toolbar.addWidget(self.search_input, 3)
        toolbar.addWidget(self.add_button)
        toolbar.addWidget(self.edit_button)
        toolbar.addWidget(self.stock_button)
        toolbar.addWidget(self.history_button)
        toolbar.addWidget(self.refresh_button)

        main_layout.addLayout(toolbar)

        # Product table

        self.table = QTableWidget()

        self.table.setColumnCount(8)

        self.table.setHorizontalHeaderLabels([
            "Product ID",
            "Product Name",
            "Barcode",
            "SKU",
            "Selling Price",
            "Purchase Price",
            "Stock",
            "Status",
        ])

        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )

        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )

        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )

        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        self.table.setColumnHidden(0, True)

        main_layout.addWidget(self.table)

        self.status_label = QLabel("Ready")

        main_layout.addWidget(self.status_label)

        # Events

        self.search_input.textChanged.connect(
            self.load_products
        )

        self.add_button.clicked.connect(
            self.add_product
        )

        self.edit_button.clicked.connect(
            self.edit_product
        )

        self.stock_button.clicked.connect(
            self.adjust_inventory
        )

        self.history_button.clicked.connect(
            self.show_history
        )

        self.refresh_button.clicked.connect(
            self.load_products
        )

        self.table.doubleClicked.connect(
            self.edit_product
        )

        self.apply_styles()

    def apply_styles(self):

        self.setStyleSheet("""
            QWidget {
                background-color: #1e1e1e;
                color: #f2f2f2;
                font-size: 13px;
            }

            QLineEdit, QDoubleSpinBox, QSpinBox {
                background-color: #303030;
                border: 1px solid #555555;
                border-radius: 5px;
                padding: 8px;
            }

            QPushButton {
                background-color: #2563eb;
                color: white;
                border: none;
                border-radius: 5px;
                padding: 9px 13px;
            }

            QPushButton:hover {
                background-color: #1d4ed8;
            }

            QTableWidget {
                background-color: #252525;
                alternate-background-color: #303030;
                gridline-color: #444444;
                selection-background-color: #2563eb;
            }

            QHeaderView::section {
                background-color: #353535;
                padding: 9px;
                border: none;
                font-weight: bold;
            }
        """)

        self.table.setAlternatingRowColors(True)

    def load_products(self):

        try:
            products = search_products(
                self.store_id,
                self.search_input.text(),
                limit=500
            )

            self.table.setRowCount(0)

            for product in products:

                row = self.table.rowCount()
                self.table.insertRow(row)

                values = [
                    product["product_id"],
                    product["name"],
                    product["barcode"] or "-",
                    product["sku"] or "-",
                    f"₹ {paise_to_money(product['selling_price_paise']):.2f}",
                    f"₹ {paise_to_money(product['purchase_price_paise']):.2f}",
                    str(product["quantity_on_hand"]),
                    (
                        "LOW STOCK"
                        if product["quantity_on_hand"]
                        <= product["reorder_level"]
                        else "IN STOCK"
                    ),
                ]

                for column, value in enumerate(values):

                    item = QTableWidgetItem(value)

                    if column == 6:
                        item.setTextAlignment(
                            Qt.AlignmentFlag.AlignCenter
                        )

                    if column == 7:
                        if value == "LOW STOCK":
                            item.setForeground(QColor("#ff6464"))
                        else:
                            item.setForeground(QColor("#4ade80"))

                    self.table.setItem(row, column, item)

            self.status_label.setText(
                f"Total products displayed: {len(products)}"
            )

        except Exception as exc:

            QMessageBox.critical(
                self,
                "Database Error",
                str(exc)
            )

    def selected_product_id(self):

        row = self.table.currentRow()

        if row < 0:
            QMessageBox.warning(
                self,
                "Selection Required",
                "Please select a product first."
            )
            return None

        return self.table.item(row, 0).text()

    def add_product(self):

        dialog = ProductDialog(self)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        data = dialog.get_data()

        try:

            if not data["name"]:
                raise ValueError("Product name is required.")

            create_product(
                tenant_id=self.tenant_id,
                store_id=self.store_id,
                name=data["name"],
                barcode=data["barcode"],
                sku=data["sku"],
                selling_price_paise=data["selling_price_paise"],
                purchase_price_paise=data["purchase_price_paise"],
                tax_rate_basis_points=data["tax_rate_basis_points"],
                opening_stock=data["opening_stock"],
                reorder_level=data["reorder_level"],
            )

            QMessageBox.information(
                self,
                "Success",
                "Product created successfully."
            )

            self.load_products()

        except Exception as exc:

            QMessageBox.critical(
                self,
                "Product Creation Failed",
                str(exc)
            )

    def edit_product(self):

        product_id = self.selected_product_id()

        if not product_id:
            return

        from desktop.services.product_service import get_product

        product = get_product(product_id)

        if not product:
            QMessageBox.warning(
                self, "Not Found", "Product no longer exists."
            )
            return

        dialog = ProductDialog(self, product)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        data = dialog.get_data()

        try:

            update_product(
                product_id=product_id,
                name=data["name"],
                barcode=data["barcode"],
                sku=data["sku"],
                selling_price_paise=data["selling_price_paise"],
                purchase_price_paise=data["purchase_price_paise"],
                tax_rate_basis_points=data["tax_rate_basis_points"],
            )

            QMessageBox.information(
                self,
                "Success",
                "Product updated successfully."
            )

            self.load_products()

        except Exception as exc:

            QMessageBox.critical(
                self,
                "Update Failed",
                str(exc)
            )

    def adjust_inventory(self):

        product_id = self.selected_product_id()

        if not product_id:
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Adjust Inventory")

        layout = QFormLayout(dialog)

        quantity = QDoubleSpinBox()
        quantity.setRange(-1000000, 1000000)
        quantity.setDecimals(3)
        quantity.setValue(1)

        reason = QLineEdit()
        reason.setPlaceholderText(
            "Example: New stock received"
        )

        layout.addRow("Quantity Change", quantity)
        layout.addRow("Reason", reason)

        save = QPushButton("Save Adjustment")
        layout.addRow(save)

        save.clicked.connect(dialog.accept)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        try:

            new_quantity = adjust_stock(
                product_id=product_id,
                quantity_delta=quantity.value(),
                reason=reason.text(),
            )

            QMessageBox.information(
                self,
                "Stock Updated",
                f"New stock quantity: {new_quantity}"
            )

            self.load_products()

        except Exception as exc:

            QMessageBox.critical(
                self,
                "Stock Adjustment Failed",
                str(exc)
            )

    def show_history(self):

        product_id = self.selected_product_id()

        if not product_id:
            return

        history = get_inventory_history(product_id)

        if not history:
            QMessageBox.information(
                self,
                "Inventory History",
                "No inventory movements found."
            )
            return

        lines = []

        for entry in history:

            lines.append(
                f"{entry['created_at']} | "
                f"{entry['movement_type']} | "
                f"Quantity: {entry['quantity_delta']}"
            )

        QMessageBox.information(
            self,
            "Inventory History",
            "\n".join(lines)
        )
