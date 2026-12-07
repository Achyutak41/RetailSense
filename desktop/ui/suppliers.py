
from __future__ import annotations

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLineEdit,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QDialog,
    QFormLayout,
    QMessageBox,
    QHeaderView,
    QAbstractItemView,
)

from PySide6.QtCore import Qt

from desktop.services.supplier_service import (
    create_supplier,
    get_supplier,
    list_suppliers,
    search_suppliers,
    update_supplier,
    set_supplier_active,
)


class SupplierDialog(QDialog):
    """Dialog for creating or editing a supplier."""

    def __init__(self, parent=None, supplier=None):
        super().__init__(parent)

        self.supplier = supplier

        self.setWindowTitle(
            "Edit Supplier" if supplier else "Add New Supplier"
        )
        self.setMinimumWidth(450)

        layout = QFormLayout(self)

        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Enter supplier name")

        self.number_input = QLineEdit()
        self.number_input.setPlaceholderText("Enter contact number")

        self.gstin_input = QLineEdit()
        self.gstin_input.setPlaceholderText("Optional GSTIN")

        self.address_input = QLineEdit()
        self.address_input.setPlaceholderText("Optional address")

        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("Optional email")

        self.contact_person_input = QLineEdit()
        self.contact_person_input.setPlaceholderText(
            "Optional contact person"
        )

        layout.addRow("Supplier Name *", self.name_input)
        layout.addRow("Supplier Number *", self.number_input)
        layout.addRow("GSTIN", self.gstin_input)
        layout.addRow("Address", self.address_input)
        layout.addRow("Email", self.email_input)
        layout.addRow("Contact Person", self.contact_person_input)

        self.save_button = QPushButton("Save Supplier")
        self.cancel_button = QPushButton("Cancel")

        buttons = QHBoxLayout()
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)

        layout.addRow(buttons)

        self.save_button.clicked.connect(self.validate_and_accept)
        self.cancel_button.clicked.connect(self.reject)

        if supplier:
            self.load_supplier(supplier)

    def load_supplier(self, supplier):
        self.name_input.setText(supplier["supplier_name"])
        self.number_input.setText(supplier["supplier_number"])
        self.gstin_input.setText(supplier["gstin"] or "")
        self.address_input.setText(supplier["address"] or "")
        self.email_input.setText(supplier["email"] or "")
        self.contact_person_input.setText(
            supplier["contact_person"] or ""
        )

    def validate_and_accept(self):
        if not self.name_input.text().strip():
            QMessageBox.warning(
                self,
                "Validation Error",
                "Supplier name is required.",
            )
            self.name_input.setFocus()
            return

        if not self.number_input.text().strip():
            QMessageBox.warning(
                self,
                "Validation Error",
                "Supplier number is required.",
            )
            self.number_input.setFocus()
            return

        self.accept()

    def get_data(self):
        return {
            "supplier_name": self.name_input.text().strip(),
            "supplier_number": self.number_input.text().strip(),
            "gstin": self.gstin_input.text().strip() or None,
            "address": self.address_input.text().strip() or None,
            "email": self.email_input.text().strip() or None,
            "contact_person": (
                self.contact_person_input.text().strip() or None
            ),
        }


class SupplierManagement(QWidget):
    """Supplier management page for a specific tenant."""

    def __init__(self, tenant_id, parent=None):
        super().__init__(parent)

        self.tenant_id = tenant_id

        self.setWindowTitle("RetailSense - Supplier Management")

        self.setup_ui()
        self.load_suppliers()

    def setup_ui(self):
        main_layout = QVBoxLayout(self)

        heading = QLabel("Supplier Management")
        heading.setStyleSheet(
            "font-size: 26px; font-weight: bold;"
        )

        subtitle = QLabel(
            "Manage supplier contacts and business details."
        )

        main_layout.addWidget(heading)
        main_layout.addWidget(subtitle)

        toolbar = QHBoxLayout()

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search supplier name or contact number..."
        )

        self.add_button = QPushButton("+ Add Supplier")
        self.edit_button = QPushButton("Edit")
        self.toggle_button = QPushButton("Deactivate")
        self.refresh_button = QPushButton("Refresh")

        toolbar.addWidget(self.search_input, 3)
        toolbar.addWidget(self.add_button)
        toolbar.addWidget(self.edit_button)
        toolbar.addWidget(self.toggle_button)
        toolbar.addWidget(self.refresh_button)

        main_layout.addLayout(toolbar)

        self.table = QTableWidget()
        self.table.setColumnCount(8)

        self.table.setHorizontalHeaderLabels([
            "Supplier ID",
            "Supplier Name",
            "Contact Number",
            "GSTIN",
            "Address",
            "Email",
            "Contact Person",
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
        self.table.setAlternatingRowColors(True)

        main_layout.addWidget(self.table)

        self.status_label = QLabel("Ready")
        main_layout.addWidget(self.status_label)

        self.search_input.textChanged.connect(
            self.load_suppliers
        )

        self.add_button.clicked.connect(
            self.add_supplier
        )

        self.edit_button.clicked.connect(
            self.edit_supplier
        )

        self.toggle_button.clicked.connect(
            self.toggle_supplier_status
        )

        self.refresh_button.clicked.connect(
            self.load_suppliers
        )

        self.table.doubleClicked.connect(
            self.edit_supplier
        )
        self.table.currentCellChanged.connect(
    self.update_toggle_button
)

        self.apply_styles()

    def apply_styles(self):
        self.setStyleSheet("""
            QWidget {
                background-color: #1e1e1e;
                color: #f2f2f2;
                font-size: 13px;
            }

            QLineEdit {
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

    def load_suppliers(self):
        try:
            search_text = self.search_input.text().strip()

            if search_text:
                suppliers = search_suppliers(
                    tenant_id=self.tenant_id,
                    search_text=search_text,
                    include_inactive=True,
                    limit=500,
                )
            else:
                suppliers = list_suppliers(
                    tenant_id=self.tenant_id,
                    include_inactive=True,
                )

            self.table.setRowCount(0)

            for supplier in suppliers:
                row = self.table.rowCount()
                self.table.insertRow(row)

                status = (
                    "ACTIVE"
                    if supplier["is_active"]
                    else "INACTIVE"
                )

                values = [
                    supplier["supplier_id"],
                    supplier["supplier_name"],
                    supplier["supplier_number"],
                    supplier["gstin"] or "-",
                    supplier["address"] or "-",
                    supplier["email"] or "-",
                    supplier["contact_person"] or "-",
                    status,
                ]

                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))

                    if column == 7:
                        if value == "ACTIVE":
                            item.setForeground(
                                Qt.GlobalColor.green
                            )
                        else:
                            item.setForeground(
                                Qt.GlobalColor.red
                            )

                    self.table.setItem(row, column, item)

            self.status_label.setText(
                f"Total suppliers displayed: {len(suppliers)}"
            )

            self.update_toggle_button()

        except Exception as exc:
            QMessageBox.critical(
                self,
                "Database Error",
                str(exc),
            )

    def selected_supplier_id(self):
        row = self.table.currentRow()

        if row < 0:
            QMessageBox.warning(
                self,
                "Selection Required",
                "Please select a supplier first.",
            )
            return None

        return self.table.item(row, 0).text()

    def add_supplier(self):
        dialog = SupplierDialog(self)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        data = dialog.get_data()

        try:
            create_supplier(
                tenant_id=self.tenant_id,
                **data,
            )

            QMessageBox.information(
                self,
                "Success",
                "Supplier created successfully.",
            )

            self.load_suppliers()

        except Exception as exc:
            QMessageBox.critical(
                self,
                "Supplier Creation Failed",
                str(exc),
            )

    def edit_supplier(self):
        supplier_id = self.selected_supplier_id()

        if not supplier_id:
            return

        supplier = get_supplier(
            supplier_id=supplier_id,
            tenant_id=self.tenant_id,
        )

        if not supplier:
            QMessageBox.warning(
                self,
                "Not Found",
                "Supplier no longer exists.",
            )
            self.load_suppliers()
            return

        dialog = SupplierDialog(self, supplier)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        data = dialog.get_data()

        try:
            update_supplier(
                supplier_id=supplier_id,
                tenant_id=self.tenant_id,
                **data,
            )

            QMessageBox.information(
                self,
                "Success",
                "Supplier updated successfully.",
            )

            self.load_suppliers()

        except Exception as exc:
            QMessageBox.critical(
                self,
                "Update Failed",
                str(exc),
            )

    def update_toggle_button(self):
        row = self.table.currentRow()

        if row < 0:
            self.toggle_button.setText("Deactivate")
            return

        status_item = self.table.item(row, 7)

        if status_item and status_item.text() == "INACTIVE":
            self.toggle_button.setText("Activate")
        else:
            self.toggle_button.setText("Deactivate")

    def toggle_supplier_status(self):
        supplier_id = self.selected_supplier_id()

        if not supplier_id:
            return

        supplier = get_supplier(
            supplier_id=supplier_id,
            tenant_id=self.tenant_id,
        )

        if not supplier:
            QMessageBox.warning(
                self,
                "Not Found",
                "Supplier no longer exists.",
            )
            self.load_suppliers()
            return

        currently_active = bool(supplier["is_active"])
        new_status = not currently_active

        action = "deactivate" if currently_active else "activate"

        answer = QMessageBox.question(
            self,
            "Confirm Status Change",
            f"Are you sure you want to {action} "
            f"{supplier['supplier_name']}?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        try:
            set_supplier_active(
                supplier_id=supplier_id,
                tenant_id=self.tenant_id,
                is_active=new_status,
            )

            QMessageBox.information(
                self,
                "Success",
                f"Supplier {action}d successfully.",
            )

            self.load_suppliers()

        except Exception as exc:
            QMessageBox.critical(
                self,
                "Status Update Failed",
                str(exc),
            )
