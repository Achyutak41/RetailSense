from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QInputDialog

from desktop.services.stock_catalogue_service import (
    ProductDraft,
    consolidate_products,
    extract_single_source,
    preview_stock_import,
    commit_stock_import,
    list_inventory_products,
    update_product_discount_percentage,
)

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

PAGE_SIZE = 100


@dataclass
class ImportSource:
    source_type: str
    display_name: str
    content: str | None = None
    file_path: str | None = None


@dataclass
class ImportSession:
    sources: list[ImportSource] = field(default_factory=list)

    def add_source(self, source: ImportSource) -> None:
        self.sources.append(source)


# ---------------------------------------------------------
# BACKGROUND EXTRACTION WORKER
# ---------------------------------------------------------

class ExtractionWorker(QThread):

    completed = Signal(object, object, object)

    def __init__(
        self,
        source: ImportSource,
        existing_products: list[ProductDraft],
    ):
        super().__init__()

        self.source = source
        self.existing_products = existing_products

    def run(self):

        try:
            result = extract_single_source(self.source)

            combined = consolidate_products(
                deepcopy(self.existing_products) + result.products
            )

            self.completed.emit(
                result,
                combined,
                None,
            )

        except Exception as exc:

            self.completed.emit(
                None,
                None,
                f"{type(exc).__name__}: {exc}",
            )


# ---------------------------------------------------------
# SOURCE SELECTION POPUP
# ---------------------------------------------------------

class SourceSelectionDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.selected_source_type = None

        self.setWindowTitle("Choose Input Source")
        self.setFixedSize(420, 190)

        layout = QVBoxLayout(self)

        heading = QLabel("Choose Input Source")
        heading.setStyleSheet(
            "font-size: 19px; font-weight: bold;"
        )

        layout.addWidget(heading)

        layout.addWidget(
            QLabel(
                "Choose WhatsApp text or one or more CSV files."
            )
        )

        grid = QGridLayout()

        choices = [
            ("WhatsApp Text", "whatsapp_text"),
            ("Upload CSV File(s)", "csv_file"),
        ]

        for index, (label, source_type) in enumerate(choices):

            button = QPushButton(label)
            button.setMinimumHeight(55)

            button.clicked.connect(
                lambda checked=False, kind=source_type:
                    self._select(kind)
            )

            grid.addWidget(button, 0, index)

        layout.addLayout(grid)

        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)

        layout.addWidget(cancel)

        self.setStyleSheet(_popup_stylesheet())

    def _select(self, source_type):

        self.selected_source_type = source_type
        self.accept()


# ---------------------------------------------------------
# WHATSAPP TEXT POPUP
# ---------------------------------------------------------

class WhatsAppTextDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Paste WhatsApp Product List")
        self.setMinimumSize(620, 420)

        layout = QVBoxLayout(self)

        title = QLabel("WhatsApp Product Information")
        title.setStyleSheet(
            "font-size: 19px; font-weight: bold;"
        )

        layout.addWidget(title)

        instruction = QLabel(
    "Paste exactly three fields: "
    "Product Name | Quantity | Purchase Price"
)

        instruction.setWordWrap(True)
        layout.addWidget(instruction)

        self.editor = QPlainTextEdit()

        self.editor.setPlaceholderText(
    "Tomato Ketchup Medium | 465 | 888.40\n"
    "Moong Dal Small | 410 | 3663.27\n"
    "Frying Pan Large | 404 | 4728.02"
)

        layout.addWidget(self.editor, 1)

        buttons = QDialogButtonBox()

        add_button = buttons.addButton(
            "Add and Preview",
            QDialogButtonBox.ButtonRole.AcceptRole,
        )

        cancel_button = buttons.addButton(
            "Cancel",
            QDialogButtonBox.ButtonRole.RejectRole,
        )

        add_button.clicked.connect(
            self._validate_and_accept
        )

        cancel_button.clicked.connect(self.reject)

        layout.addWidget(buttons)

        self.setStyleSheet(_popup_stylesheet())
        self.editor.setFocus()

    def _validate_and_accept(self):

        if not self.editor.toPlainText().strip():

            QMessageBox.warning(
                self,
                "Empty Input",
                "Paste at least one product row.",
            )

            self.editor.setFocus()
            return

        self.accept()

    def get_text(self):

        return self.editor.toPlainText().strip()


# ---------------------------------------------------------
# INDIVIDUAL PRODUCT EDIT POPUP
# ---------------------------------------------------------

class ProductEditDialog(QDialog):
    """Edit one temporary import row before it is saved to inventory."""

    def __init__(self, product: ProductDraft, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Edit Imported Product")
        self.setMinimumWidth(470)

        layout = QVBoxLayout(self)

        title = QLabel("Edit Product Details")
        title.setStyleSheet("font-size: 19px; font-weight: bold;")
        layout.addWidget(title)

        form = QGridLayout()

        form.addWidget(QLabel("Product Name *"), 0, 0)
        self.name_input = QLineEdit(product.name or "")
        form.addWidget(self.name_input, 0, 1)

        form.addWidget(QLabel("Quantity *"), 1, 0)
        self.quantity_input = QLineEdit(
            format(product.quantity, "f") if product.quantity is not None else ""
        )
        form.addWidget(self.quantity_input, 1, 1)

        form.addWidget(QLabel("Purchase Price (₹) *"), 2, 0)
        self.price_input = QLineEdit(
            f"{product.mrp_paise / 100:.2f}"
            if product.mrp_paise is not None else ""
        )
        form.addWidget(self.price_input, 2, 1)

        layout.addLayout(form)

        buttons = QDialogButtonBox()
        save_button = buttons.addButton(
            "Review Changes", QDialogButtonBox.ButtonRole.AcceptRole
        )
        cancel_button = buttons.addButton(
            "Cancel", QDialogButtonBox.ButtonRole.RejectRole
        )
        save_button.clicked.connect(self._validate_and_accept)
        cancel_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

        self.setStyleSheet(_popup_stylesheet())

    def _validate_and_accept(self):
        if not self.name_input.text().strip():
            QMessageBox.warning(self, "Validation", "Product name is required.")
            self.name_input.setFocus()
            return

        try:
            quantity = Decimal(self.quantity_input.text().strip())
            if not quantity.is_finite() or quantity <= 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            QMessageBox.warning(
                self, "Invalid Quantity", "Enter a quantity greater than zero."
            )
            self.quantity_input.setFocus()
            return

        try:
            price = Decimal(
                self.price_input.text().strip().replace(",", "").replace("₹", "")
            )
            if not price.is_finite() or price < 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            QMessageBox.warning(
                self, "Invalid Purchase Price", "Enter a valid purchase price (zero or greater)."
            )
            self.price_input.setFocus()
            return

        self.accept()

    def get_data(self):
        quantity = Decimal(self.quantity_input.text().strip())
        price = Decimal(
            self.price_input.text().strip().replace(",", "").replace("₹", "")
        )
        purchase_price_paise = int(
            (price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
        return {
            "name": self.name_input.text().strip(),
            "quantity": quantity,
            "mrp_paise": purchase_price_paise,
        }


def _popup_stylesheet():

    return """
        QDialog {
            background-color: #252525;
            color: #f2f2f2;
        }

        QLabel {
            color: #f2f2f2;
        }

        QLineEdit, QPlainTextEdit {
            background-color: #303030;
            color: white;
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
    """


# ---------------------------------------------------------
# MAIN STOCK REGISTRATION SCREEN
# ---------------------------------------------------------
class SavedInventoryDialog(QDialog):

    def __init__(self, store_id: str, parent=None):
        super().__init__(parent)

        self.store_id = store_id
        self.products = []

        self.setWindowTitle("Saved Inventory")
        self.resize(1050, 650)

        root = QVBoxLayout(self)

        heading = QLabel("Saved Product Inventory")
        heading.setStyleSheet(
            "font-size: 21px; font-weight: bold;"
        )
        root.addWidget(heading)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search saved product name..."
        )

        root.addWidget(self.search_input)

        self.table = QTableWidget(0, 6)

        self.table.setHorizontalHeaderLabels([
            "Product Name",
            "Purchase Price",
            "Discount %",
            "Selling Price",
            "Available Stock",
            "Product ID",
        ])

        self.table.setColumnHidden(5, True)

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

        root.addWidget(self.table, 1)

        actions = QHBoxLayout()

        self.discount_button = QPushButton(
            "Edit Discount Percentage"
        )

        self.refresh_button = QPushButton("Refresh")

        actions.addWidget(self.discount_button)
        actions.addWidget(self.refresh_button)
        actions.addStretch(1)

        root.addLayout(actions)

        self.search_input.textChanged.connect(
            self.load_products
        )

        self.refresh_button.clicked.connect(
            self.load_products
        )

        self.discount_button.clicked.connect(
            self.edit_discount
        )

        self.load_products()

    def load_products(self):

        try:
            self.products = list_inventory_products(
                store_id=self.store_id,
                search_text=self.search_input.text(),
                limit=5000,
            )

        except Exception as exc:
            QMessageBox.critical(
                self,
                "Inventory Error",
                str(exc),
            )
            return

        self.table.setRowCount(len(self.products))

        for row, product in enumerate(self.products):

            discount = (
                product["discount_percentage_basis_points"] / 100
            )

            values = (
                product["name"],
                f"₹ {product['purchase_price_paise'] / 100:.2f}",
                f"{discount:.2f}%",
                f"₹ {product['selling_price_paise'] / 100:.2f}",
                str(product["quantity_on_hand"]),
                product["product_id"],
            )

            for column, value in enumerate(values):

                self.table.setItem(
                    row,
                    column,
                    QTableWidgetItem(str(value)),
                )

    def edit_discount(self):

        row = self.table.currentRow()

        if row < 0 or row >= len(self.products):

            QMessageBox.information(
                self,
                "Select Product",
                "Select a saved product first.",
            )

            return

        product = self.products[row]

        current_discount = (
            product["discount_percentage_basis_points"] / 100
        )

        value, accepted = QInputDialog.getDouble(
            self,
            "Product Discount",
            f"Discount percentage for {product['name']}:",
            current_discount,
            0.00,
            100.00,
            2,
        )

        if not accepted:
            return

        try:
            result = update_product_discount_percentage(
                product_id=product["product_id"],
                store_id=self.store_id,
                discount_percentage=value,
            )

        except Exception as exc:

            QMessageBox.critical(
                self,
                "Discount Update Failed",
                str(exc),
            )

            return

        QMessageBox.information(
            self,
            "Discount Updated",
            f"Product: {product['name']}\n"
            f"Purchase Price: "
            f"₹ {result['purchase_price_paise'] / 100:.2f}\n"
            f"Discount: {value:.2f}%\n"
            f"Selling Price: "
            f"₹ {result['selling_price_paise'] / 100:.2f}",
        )

        self.load_products()

class StockRegistration(QWidget):

    def __init__(
        self,
        tenant_id: str,
        store_id: str,
        parent=None,
    ):

        super().__init__(parent)

        self.tenant_id = tenant_id
        self.store_id = store_id

        self.session = ImportSession()

        self.extracted_products: list[ProductDraft] = []
        self.extraction_warnings: list[str] = []

        self._pending_sources: list[ImportSource] = []
        self._worker: ExtractionWorker | None = None

        self.current_page = 0

        self.setWindowTitle(
            "RetailSense - Stock Registration"
        )

        self._build_ui()
        self._refresh_sources()
        self._render_preview()

    # -----------------------------------------------------
    # BUILD UI
    # -----------------------------------------------------

    def _build_ui(self):

        root = QVBoxLayout(self)
        root.setSpacing(10)

        heading = QLabel("Smart Stock Registration")
        heading.setStyleSheet(
            "font-size: 26px; font-weight: bold;"
        )

        subtitle = QLabel(
            "Add WhatsApp text or CSV files. Entries appear "
            "automatically. Large imports are processed in the background."
        )

        subtitle.setWordWrap(True)

        root.addWidget(heading)
        root.addWidget(subtitle)

        source_row = QHBoxLayout()

        self.add_source_button = QPushButton(
            "+ Upload / Add Source"
        )

        self.add_source_button.setMinimumHeight(48)
        self.add_source_button.setMinimumWidth(230)

        source_row.addWidget(self.add_source_button)
        source_row.addStretch(1)

        root.addLayout(source_row)

        self.source_summary = QLabel(
            "No sources added yet."
        )

        self.source_summary.setWordWrap(True)
        root.addWidget(self.source_summary)

        self.status_label = QLabel(
            "Waiting for input."
        )

        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.warning_label = QLabel("")
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            "color: #ffb4a2;"
        )

        root.addWidget(self.warning_label)

        table_title = QLabel(
            "Imported Product Preview — Edit each row"
        )

        table_title.setStyleSheet(
            "font-size: 18px; font-weight: bold;"
        )

        root.addWidget(table_title)

        self.table = QTableWidget(0, 4)

        self.table.setHorizontalHeaderLabels([
            "Product Name",
            "Quantity",
            "Purchase Price",
            "Action",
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

        self.table.setSortingEnabled(False)

        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        self.table.setAlternatingRowColors(True)

        root.addWidget(self.table, 1)

        # Pagination

        pager = QHBoxLayout()

        self.previous_page_button = QPushButton("Previous")

        self.page_label = QLabel("Page 0 of 0")
        self.page_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.next_page_button = QPushButton("Next")

        pager.addStretch(1)
        pager.addWidget(self.previous_page_button)
        pager.addWidget(self.page_label)
        pager.addWidget(self.next_page_button)
        pager.addStretch(1)

        root.addLayout(pager)

        # Footer

        footer = QHBoxLayout()

        self.grand_total_label = QLabel(
    "Grand Total: ₹ 0.00"
        )

        self.grand_total_label.setStyleSheet(
    "font-size: 17px; font-weight: bold;"
        )

        self.commit_button = QPushButton(
    "Confirm & Save to Inventory"
        )

        self.commit_button.setEnabled(False)

        self.inventory_button = QPushButton(
    "Manage Saved Inventory"
)

        self.reset_button = QPushButton(
    "Clear Import Session"
)

        footer.addWidget(self.grand_total_label)
        footer.addStretch(1)
        footer.addWidget(self.inventory_button)
        footer.addWidget(self.commit_button)
        footer.addWidget(self.reset_button)

        root.addLayout(footer)

        self.commit_button.clicked.connect(
         self._commit_import_to_inventory
            )

        self.inventory_button.clicked.connect(
    self._open_saved_inventory
        )

        # Events

        self.add_source_button.clicked.connect(
            self._open_source_options
        )

        self.reset_button.clicked.connect(
            self._reset_session
        )

        self.previous_page_button.clicked.connect(
            self._previous_page
        )

        self.next_page_button.clicked.connect(
            self._next_page
        )

        self.setStyleSheet("""
            QWidget {
                background-color: #1e1e1e;
                color: #f2f2f2;
                font-size: 13px;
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

            QPushButton:disabled {
                background-color: #555555;
                color: #bbbbbb;
            }

            QLineEdit, QPlainTextEdit {
                background-color: #303030;
                border: 1px solid #555555;
                border-radius: 5px;
                padding: 8px;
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

    # -----------------------------------------------------
    # SOURCE SELECTION
    # -----------------------------------------------------

    def _open_source_options(self):

        dialog = SourceSelectionDialog(self)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        if dialog.selected_source_type == "whatsapp_text":
            self._open_whatsapp_editor()

        elif dialog.selected_source_type == "csv_file":
            self._choose_csv_files()

    # -----------------------------------------------------
    # WHATSAPP
    # -----------------------------------------------------

    def _open_whatsapp_editor(self):

        dialog = WhatsAppTextDialog(self)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        text = dialog.get_text()

        if not text:
            QMessageBox.warning(
                self,
                "Empty Input",
                "Paste at least one product row.",
            )
            return

        source = ImportSource(
            source_type="whatsapp_text",
            display_name=(
                f"WhatsApp Text {len(self.session.sources) + 1}"
            ),
            content=text,
        )

        self._enqueue_sources([source])

    # -----------------------------------------------------
    # CSV UPLOAD
    # -----------------------------------------------------

    def _choose_csv_files(self):

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Product CSV File(s)",
            str(Path.home()),
            "CSV Files (*.csv);;All Files (*.*)",
        )

        if not paths:
            return

        sources = [
            ImportSource(
                source_type="csv_file",
                display_name=Path(path).name,
                file_path=path,
            )
            for path in paths
        ]

        self._enqueue_sources(sources)

    # -----------------------------------------------------
    # QUEUE SOURCES
    # -----------------------------------------------------

    def _enqueue_sources(self, sources: list[ImportSource]):

        for source in sources:
            self.session.add_source(source)
            self._pending_sources.append(source)

        # Update source summary BEFORE extraction starts.
        self._refresh_sources()

        self.add_source_button.setEnabled(False)
        self.reset_button.setEnabled(False)
        self.table.setEnabled(False)
        self._refresh_commit_button()

        self.status_label.setText(
            f"Queued {len(sources)} source(s). "
            "Extracting in the background..."
        )

        self._process_next_source()

    # -----------------------------------------------------
    # START NEXT BACKGROUND JOB
    # -----------------------------------------------------

    def _process_next_source(self):

        if self._worker is not None or not self._pending_sources:

            if (
                self._worker is None
                and not self._pending_sources
            ):

                self.add_source_button.setEnabled(True)
                self.reset_button.setEnabled(True)
                self.table.setEnabled(True)

                self.status_label.setText(
                    f"Ready. {len(self.extracted_products):,} "
                    "product row(s) in preview."
                )
                self._refresh_commit_button()

            return

        source = self._pending_sources.pop(0)

        self.status_label.setText(
            f"Extracting {source.display_name} in the background. "
            "The window should remain responsive..."
        )

        worker = ExtractionWorker(
            source,
            self.extracted_products,
        )

        self._worker = worker

        worker.completed.connect(
            self._on_source_processed
        )

        worker.finished.connect(
            self._on_worker_finished
        )

        worker.finished.connect(
            worker.deleteLater
        )

        worker.start()

    # -----------------------------------------------------
    # BACKGROUND JOB COMPLETED
    # -----------------------------------------------------

    def _on_source_processed(
        self,
        result,
        combined_products,
        error,
    ):

        if error:

            self.extraction_warnings.append(error)
            self._refresh_warnings()

            self.status_label.setText(
                "Source extraction failed. See warning details below."
            )

            return

        self.extraction_warnings.extend(
            result.warnings
        )

        self.extracted_products = combined_products
        self.current_page = 0

        self._refresh_warnings()
        self._render_preview()

        self.status_label.setText(
            f"Source processed. "
            f"{len(result.products):,} row(s) extracted; "
            f"{len(self.extracted_products):,} consolidated row(s) "
            f"in preview; {len(result.warnings)} warning(s)."
        )
        self._refresh_commit_button()

    def _on_worker_finished(self):

        self._worker = None
        self._process_next_source()

    # -----------------------------------------------------
    # SOURCE SUMMARY
    # -----------------------------------------------------

    def _refresh_sources(self):

        if not self.session.sources:

            self.source_summary.setText(
                "No sources added yet."
            )

            return

        counts = {}
        names = []

        for source in self.session.sources:

            counts[source.source_type] = (
                counts.get(source.source_type, 0) + 1
            )

            names.append(source.display_name)

        count_text = ", ".join(
            f"{count} {kind.replace('_', ' ')}"
            for kind, count in sorted(counts.items())
        )

        self.source_summary.setText(
            f"Sources in this import "
            f"({len(self.session.sources)}): {count_text}\n"
            + " • ".join(names)
        )

    # -----------------------------------------------------
    # WARNINGS
    # -----------------------------------------------------

    def _refresh_warnings(self):

        if not self.extraction_warnings:
            self.warning_label.clear()
            return

        visible = self.extraction_warnings[-6:]

        text = "Warnings:\n" + "\n".join(
            f"• {item}" for item in visible
        )

        hidden = len(self.extraction_warnings) - len(visible)

        if hidden:
            text += f"\n• {hidden:,} earlier warning(s) hidden."

        self.warning_label.setText(text)

    # -----------------------------------------------------
    # RENDER PAGINATED PREVIEW
    # -----------------------------------------------------

    def _render_preview(self):

        total_products = len(self.extracted_products)

        page_count = (
            total_products + PAGE_SIZE - 1
        ) // PAGE_SIZE

        if page_count == 0:

            self.current_page = 0
            self.table.setRowCount(0)

            self.page_label.setText("Page 0 of 0")

            self.previous_page_button.setEnabled(False)
            self.next_page_button.setEnabled(False)

            self.grand_total_label.setText(
                "Grand Total: ₹ 0.00"
            )
            self._refresh_commit_button()

            return

        self.current_page = max(
            0,
            min(self.current_page, page_count - 1),
        )

        start = self.current_page * PAGE_SIZE
        end = min(start + PAGE_SIZE, total_products)

        current_rows = self.extracted_products[start:end]

        # Populate only 100 visible rows.
        self.table.setUpdatesEnabled(False)

        self.table.setRowCount(len(current_rows))
        self.table.clearContents()

        for visible_row, product in enumerate(current_rows):

            absolute_index = start + visible_row

            quantity = (
                format(product.quantity, "f")
                if product.quantity is not None
                else "NOT DETECTED"
            )

            mrp = (
                f"₹ {product.mrp_paise / 100:,.2f}"
                if product.mrp_paise is not None
                else "NOT DETECTED"
            )

            # Duplicate products retain the first valid purchase price.

            tooltip_parts = [
                f"Source(s): {', '.join(product.source_names)}",
                f"Match method: {product.match_method or 'Not merged'}",
            ]

            if product.review_reasons:
                tooltip_parts.extend(
                    product.review_reasons
                )

            tooltip = "\n".join(tooltip_parts)

            values = (
                product.name,
                quantity,
                mrp,
            )

            for column, value in enumerate(values):

                item = QTableWidgetItem(str(value))
                item.setToolTip(tooltip)

                self.table.setItem(
                    visible_row,
                    column,
                    item,
                )

            edit_button = QPushButton("Edit")

            edit_button.clicked.connect(
                lambda checked=False, row_index=absolute_index:
                    self._edit_product_row(row_index)
            )

            self.table.setCellWidget(
                visible_row,
                3,
                edit_button,
            )

        self.table.setUpdatesEnabled(True)
        self.table.viewport().update()

        self.page_label.setText(
            f"Page {self.current_page + 1} of {page_count} "
            f"({start + 1:,}-{end:,} of {total_products:,})"
        )

        self.previous_page_button.setEnabled(
            self.current_page > 0
        )

        self.next_page_button.setEnabled(
            self.current_page < page_count - 1
        )

        # Calculate total over every imported product.
        total_paise = Decimal("0")
        incomplete_rows = 0

        for product in self.extracted_products:

            if (
                product.quantity is None
                or product.mrp_paise is None
            ):
                incomplete_rows += 1
            else:
                total_paise += (
                    product.quantity * product.mrp_paise
                )

        total_rupees = total_paise / Decimal("100")

        total_text = (
            f"Grand Total: ₹ {total_rupees:,.2f}"
        )

        if incomplete_rows:
            total_text += (
                f" ({incomplete_rows:,} incomplete row(s) excluded)"
            )

        self.grand_total_label.setText(total_text)
        self._refresh_commit_button()

    # -----------------------------------------------------
    # PAGE NAVIGATION
    # -----------------------------------------------------

    def _previous_page(self):

        if self.current_page > 0:
            self.current_page -= 1
            self._render_preview()

    def _next_page(self):

        page_count = (
            len(self.extracted_products) + PAGE_SIZE - 1
        ) // PAGE_SIZE

        if self.current_page + 1 < page_count:
            self.current_page += 1
            self._render_preview()

    # -----------------------------------------------------
    # EDIT INDIVIDUAL PRODUCT
    # -----------------------------------------------------

    def _edit_product_row(self, row_index: int):
        if row_index < 0 or row_index >= len(self.extracted_products):
            return

        product = self.extracted_products[row_index]
        dialog = ProductEditDialog(product, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        updated = dialog.get_data()

        old_values = (
            f"Product: {product.name}\n"
            f"Quantity: {product.quantity if product.quantity is not None else 'Missing'}\n"
            f"Purchase Price: "
            f"{f'₹ {product.mrp_paise / 100:.2f}' if product.mrp_paise is not None else 'Missing'}"
        )
        new_values = (
            f"Product: {updated['name']}\n"
            f"Quantity: {updated['quantity']}\n"
            f"Purchase Price: ₹ {updated['mrp_paise'] / 100:.2f}"
        )

        answer = QMessageBox.question(
            self,
            "Confirm Product Changes",
            f"Old details:\n{old_values}\n\n"
            f"New details:\n{new_values}\n\n"
            "Apply these changes to this temporary preview row?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        product.name = updated["name"]
        product.quantity = updated["quantity"]
        product.mrp_paise = updated["mrp_paise"]
        product.mrp_values_paise = [updated["mrp_paise"]]
        product.review_reasons = [
            reason for reason in product.review_reasons
            if not reason.startswith((
                "Quantity is missing or invalid",
                "MRP price is missing or invalid",
                "Purchase price is missing or invalid",
            ))
        ]
        product.review_reasons.append("Manually edited and confirmed in preview.")

        self._render_preview()
        self.status_label.setText(
            f"'{product.name}' updated in the temporary preview. "
            "No database changes were made."
        )

    # -----------------------------------------------------
    # CLEAR SESSION
    # -----------------------------------------------------

    def _reset_session(self):
        if self._worker is not None or self._pending_sources:
            QMessageBox.information(
                self,
                "Import In Progress",
                "Please wait for current source processing to finish.",
            )
            return

        if not self.session.sources and not self.extracted_products:
            return

        answer = QMessageBox.question(
            self,
            "Clear Import Session",
            "Remove all WhatsApp and CSV sources and clear the preview?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.session = ImportSession()
        self.extracted_products = []
        self.extraction_warnings = []
        self.current_page = 0

        self._refresh_sources()
        self._refresh_warnings()
        self._render_preview()
        self._refresh_commit_button()
        self.status_label.setText("Import session cleared.")

    # -----------------------------------------------------
    # COMMIT BUTTON STATE
    # -----------------------------------------------------

    def _refresh_commit_button(self):
        """Keep Confirm clickable after extraction; validate on click."""
        extraction_running = (
            self._worker is not None or bool(self._pending_sources)
        )
        has_preview_rows = bool(self.extracted_products)
        self.commit_button.setEnabled(has_preview_rows and not extraction_running)

        if extraction_running:
            tooltip = "Wait until all source files finish processing."
        elif not has_preview_rows:
            tooltip = "Add WhatsApp text or a CSV file to create a preview."
        else:
            tooltip = "Click to validate the preview and save approved stock to inventory."
        self.commit_button.setToolTip(tooltip)

    def _get_import_validation_errors(self) -> list[str]:
        """Return row-level validation messages without changing the database."""
        errors = []
        for row_number, product in enumerate(self.extracted_products, start=1):
            name = (product.name or "").strip()
            label = name or f"Preview row {row_number}"

            if not name:
                errors.append(f"Row {row_number}: product name is required.")

            try:
                quantity = Decimal(str(product.quantity))
                if not quantity.is_finite() or quantity <= 0:
                    raise InvalidOperation
            except (InvalidOperation, TypeError, ValueError):
                errors.append(f"{label}: quantity must be greater than zero.")

            price = product.mrp_paise
            if not isinstance(price, int) or price < 0:
                errors.append(f"{label}: enter a valid purchase price (₹0.00 or more).")

            # Duplicate-name rows use the first valid price retained by
            # consolidate_products; later duplicate prices are not conflicts.

        return errors

    # -----------------------------------------------------
    # SAVED INVENTORY / DISCOUNTS
    # -----------------------------------------------------

    def _open_saved_inventory(self):
        dialog = SavedInventoryDialog(store_id=self.store_id, parent=self)
        dialog.exec()

    # -----------------------------------------------------
    # CONFIRM AND SAVE IMPORT
    # -----------------------------------------------------

    def _commit_import_to_inventory(self):
        if self._worker is not None or self._pending_sources:
            QMessageBox.information(
                self,
                "Import In Progress",
                "Wait until all source extraction is complete.",
            )
            return

        if not self.extracted_products:
            QMessageBox.warning(
                self,
                "No Products",
                "There are no extracted products to save.",
            )
            return

        self._refresh_commit_button()
        validation_errors = self._get_import_validation_errors()
        if validation_errors:
            visible_errors = validation_errors[:20]
            message = "Correct these rows using the Edit button in the preview:\n\n"
            message += "\n".join(f"• {error}" for error in visible_errors)
            if len(validation_errors) > len(visible_errors):
                message += f"\n• {len(validation_errors) - len(visible_errors)} more issue(s)."
            QMessageBox.warning(self, "Import Needs Review", message)
            return

        try:
            matches = preview_stock_import(
                store_id=self.store_id,
                products=self.extracted_products,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Import Validation Failed", str(exc))
            return

        price_decisions = {}
        new_count = 0
        existing_count = 0

        for match in matches:
            if match.ambiguous:
                QMessageBox.warning(
                    self,
                    "Ambiguous Product",
                    f"'{match.product_name}' matches {match.matching_count} saved products.\n\n"
                    "The import has been stopped. Resolve the duplicate records "
                    "before importing this product.",
                )
                return

            if match.product_id is None:
                new_count += 1
                continue

            existing_count += 1
            old_price = match.existing_purchase_price_paise
            incoming_price = match.incoming_purchase_price_paise

            if old_price == incoming_price:
                continue

            message = QMessageBox(self)
            message.setWindowTitle("Purchase Price Difference")
            message.setIcon(QMessageBox.Icon.Question)
            message.setText(f"Existing product: {match.product_name}")
            message.setInformativeText(
                f"Existing purchase price: ₹ {old_price / 100:.2f}\n"
                f"Incoming purchase price: ₹ {incoming_price / 100:.2f}\n\n"
                "Choose how to handle this price difference."
            )

            update_button = message.addButton(
                "Update Purchase Price", QMessageBox.ButtonRole.AcceptRole
            )
            keep_button = message.addButton(
                "Keep Existing Price", QMessageBox.ButtonRole.DestructiveRole
            )
            cancel_button = message.addButton(
                "Cancel Import", QMessageBox.ButtonRole.RejectRole
            )
            message.exec()
            clicked = message.clickedButton()

            if clicked is cancel_button:
                return
            if clicked is update_button:
                price_decisions[match.draft_index] = "update"
            elif clicked is keep_button:
                price_decisions[match.draft_index] = "keep"
            else:
                return

        total_quantity = sum(
            (Decimal(str(product.quantity)) for product in self.extracted_products),
            Decimal("0"),
        )

        answer = QMessageBox.question(
            self,
            "Confirm Stock Import",
            f"New products: {new_count}\n"
            f"Existing products matched: {existing_count}\n"
            f"Total incoming quantity: {total_quantity}\n\n"
            "Save all approved records to the permanent RetailSense inventory database?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.commit_button.setEnabled(False)
        self.add_source_button.setEnabled(False)
        self.reset_button.setEnabled(False)

        try:
            summary = commit_stock_import(
                tenant_id=self.tenant_id,
                store_id=self.store_id,
                products=self.extracted_products,
                price_decisions=price_decisions,
            )
        except Exception as exc:
            self.add_source_button.setEnabled(True)
            self.reset_button.setEnabled(True)
            self._refresh_commit_button()
            QMessageBox.critical(
                self,
                "Stock Import Failed",
                f"The import was not completed.\n\n{exc}",
            )
            return

        QMessageBox.information(
            self,
            "Stock Import Successful",
            f"Import ID: {summary.import_id}\n\n"
            f"New products created: {summary.created_products}\n"
            f"Existing products updated: {summary.updated_products}\n"
            f"Total stock added: {summary.total_quantity_added}\n"
            f"Purchase prices updated: {summary.purchase_prices_updated}\n"
            f"Purchase prices preserved: {summary.purchase_prices_preserved}",
        )

        # Clear the temporary preview only after the transaction succeeds.
        self.session = ImportSession()
        self.extracted_products = []
        self.extraction_warnings = []
        self.current_page = 0
        self._refresh_sources()
        self._refresh_warnings()
        self._render_preview()
        self._refresh_commit_button()
        self.add_source_button.setEnabled(True)
        self.reset_button.setEnabled(True)
        self.status_label.setText(
            "Stock import saved successfully to the permanent inventory."
        )

        self._open_saved_inventory()
