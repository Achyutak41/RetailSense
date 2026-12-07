from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QTableWidget,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)
from PySide6.QtWidgets import QTableWidgetItem

from desktop.services.stock_import_service import (
    extract_import_sources,
)

# ---------------------------------------------------------
# IMPORT DATA STRUCTURES
# ---------------------------------------------------------

@dataclass
class ImportSource:
    """One input source attached to the current stock-import session."""

    source_type: str
    display_name: str
    content: Optional[str] = None
    file_path: Optional[str] = None


@dataclass
class ImportSession:
    """Temporary in-memory stock import."""

    sources: list[ImportSource] = field(default_factory=list)

    def add_source(self, source: ImportSource) -> None:
        self.sources.append(source)


# ---------------------------------------------------------
# SOURCE SELECTION POPUP
# ---------------------------------------------------------

class SourceSelectionDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.selected_source_type = None

        self.setWindowTitle("Choose Input Source")
        self.setFixedSize(440, 260)
        

        layout = QVBoxLayout(self)

        heading = QLabel("Choose Input Source")
        heading.setStyleSheet(
            "font-size: 19px; font-weight: bold;"
        )

        subtitle = QLabel(
            "Select how you want to provide product information."
        )
        subtitle.setWordWrap(True)

        layout.addWidget(heading)
        layout.addWidget(subtitle)

        grid = QGridLayout()
        grid.setSpacing(12)

        sources = [
            ("WhatsApp Text", "whatsapp_text"),
            ("Product List Image", "product_list_image"),
            ("GST Purchase Invoice", "gst_invoice"),
            ("Voice Recording", "voice_recording"),
        ]

        for index, (label, source_type) in enumerate(sources):

            button = QPushButton(label)
            button.setMinimumHeight(55)

            button.clicked.connect(
                lambda checked=False, value=source_type:
                    self.select_source(value)
            )

            grid.addWidget(
                button,
                index // 2,
                index % 2,
            )

        layout.addLayout(grid)

        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)

        layout.addWidget(cancel_button)

        self.setStyleSheet("""
            QDialog {
                background-color: #252525;
                color: white;
            }

            QLabel {
                color: #f2f2f2;
            }

            QPushButton {
                background-color: #2563eb;
                color: white;
                border: none;
                border-radius: 5px;
                padding: 10px;
            }

            QPushButton:hover {
                background-color: #1d4ed8;
            }
        """)

    def select_source(self, source_type):

        self.selected_source_type = source_type
        self.accept()


# ---------------------------------------------------------
# WHATSAPP TEXT POPUP
# ---------------------------------------------------------

class WhatsAppTextDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Add WhatsApp Product Details")
        self.setMinimumSize(550, 370)

        layout = QVBoxLayout(self)

        heading = QLabel("WhatsApp Product Information")
        heading.setStyleSheet(
            "font-size: 19px; font-weight: bold;"
        )

        instruction = QLabel(
            "Copy the product message from WhatsApp and paste it below."
        )
        instruction.setWordWrap(True)

        layout.addWidget(heading)
        layout.addWidget(instruction)

        self.editor = QPlainTextEdit()

        self.editor.setPlaceholderText(
            "Paste WhatsApp product details here...\n\n"
            "Example format:\n"
            "Product name - Quantity - MRP"
        )

        layout.addWidget(self.editor)

        buttons = QDialogButtonBox()

        self.add_button = buttons.addButton(
            "Add to Import Session",
            QDialogButtonBox.ButtonRole.AcceptRole,
        )

        self.cancel_button = buttons.addButton(
            "Cancel",
            QDialogButtonBox.ButtonRole.RejectRole,
        )

        self.add_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)

        layout.addWidget(buttons)

        self.setStyleSheet("""
            QDialog {
                background-color: #252525;
                color: white;
            }

            QLabel {
                color: #f2f2f2;
            }

            QPlainTextEdit {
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
        """)

    def get_text(self):

        return self.editor.toPlainText().strip()


# ---------------------------------------------------------
# MAIN STOCK REGISTRATION SCREEN
# ---------------------------------------------------------

class StockRegistration(QWidget):

    def __init__(self, tenant_id: str, store_id: str, parent=None):

        super().__init__(parent)

        self.tenant_id = tenant_id
        self.store_id = store_id

        self.session = ImportSession()
        self.extracted_products = []

        self.setWindowTitle("RetailSense - Stock Registration")

        self._build_ui()
        self._refresh_sources()

    # -----------------------------------------------------
    # BUILD MAIN SCREEN
    # -----------------------------------------------------

    def _build_ui(self):

        root = QVBoxLayout(self)
        root.setSpacing(12)

        heading = QLabel("Smart Stock Registration")

        heading.setStyleSheet(
            "font-size: 26px; font-weight: bold;"
        )

        subtitle = QLabel(
            "Add at least one source. Additional sources are optional "
            "and are added to the same import session automatically."
        )

        subtitle.setWordWrap(True)

        root.addWidget(heading)
        root.addWidget(subtitle)

        # Upload source button

        self.add_source_button = QPushButton(
            "+ Upload / Add Source"
        )

        self.add_source_button.setMinimumHeight(52)
        self.add_source_button.setMinimumWidth(230)

        source_button_row = QHBoxLayout()

        source_button_row.addWidget(
            self.add_source_button
        )

        source_button_row.addStretch(1)

        root.addLayout(source_button_row)

        # Source summary

        self.source_summary = QLabel(
            "No sources added yet."
        )

        self.source_summary.setWordWrap(True)

        self.source_summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        root.addWidget(self.source_summary)

        # Product preview heading

        table_heading = QLabel(
            "Imported Product Preview"
        )

        table_heading.setStyleSheet(
            "font-size: 18px; font-weight: bold;"
        )

        root.addWidget(table_heading)

        # Product table

        self.table = QTableWidget(0, 4)

        self.table.setHorizontalHeaderLabels([
            "Item Code (Barcode)",
            "Item",
            "Qty",
            "MRP Price",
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

        self.table.setAlternatingRowColors(True)

        root.addWidget(self.table, 1)

        # Bottom section

        footer = QHBoxLayout()

        self.grand_total_label = QLabel(
            "Grand Total: ₹ 0.00"
        )

        self.grand_total_label.setStyleSheet(
            "font-size: 17px; font-weight: bold;"
        )

        self.reset_button = QPushButton(
            "Clear Import Session"
        )

        self.review_button = QPushButton(
            "Continue to Review"
        )

        self.review_button.setEnabled(False)

        footer.addWidget(self.grand_total_label)

        footer.addStretch(1)

        footer.addWidget(self.reset_button)
        footer.addWidget(self.review_button)

        root.addLayout(footer)

        # Button connections

        self.add_source_button.clicked.connect(
            self._open_source_options
        )

        self.reset_button.clicked.connect(
            self._reset_session
        )

        self.review_button.clicked.connect(
            self._continue_to_review
        )

        # Main screen styling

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
                padding: 10px 13px;
            }

            QPushButton:hover {
                background-color: #1d4ed8;
            }

            QPushButton:disabled {
                background-color: #555555;
                color: #bbbbbb;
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
    # OPEN SOURCE SELECTION POPUP
    # -----------------------------------------------------

    def _open_source_options(self):

        dialog = SourceSelectionDialog(self)

        result = dialog.exec()

        if result != QDialog.DialogCode.Accepted:
            return

        source_type = dialog.selected_source_type

        if source_type == "whatsapp_text":

            self._open_whatsapp_editor()

        elif source_type == "product_list_image":

            self._choose_product_image()

        elif source_type == "gst_invoice":

            self._choose_invoice()

        elif source_type == "voice_recording":

            self._choose_voice_recording()

    # -----------------------------------------------------
    # OPEN WHATSAPP EDITOR POPUP
    # -----------------------------------------------------

    def _open_whatsapp_editor(self):

        dialog = WhatsAppTextDialog(self)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        text = dialog.get_text()

        if not text:

            QMessageBox.warning(
                self,
                "Empty Message",
                "Please paste WhatsApp product information.",
            )

            return

        source = ImportSource(
            source_type="whatsapp_text",
            display_name="WhatsApp Text",
            content=text,
        )

        self.session.add_source(source)

        self._refresh_sources()

        QMessageBox.information(
            self,
            "Source Added",
            "WhatsApp text added to the import session.",
        )

    # -----------------------------------------------------
    # PRODUCT LIST IMAGE
    # -----------------------------------------------------

    def _choose_product_image(self):

        self._choose_file(
            source_type="product_list_image",
            title="Select Product List Image",
            filters=(
                "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)"
            ),
        )

    # -----------------------------------------------------
    # GST PURCHASE INVOICE
    # -----------------------------------------------------

    def _choose_invoice(self):

        self._choose_file(
            source_type="gst_invoice",
            title="Select GST Purchase Invoice",
            filters=(
                "Invoices (*.pdf *.png *.jpg *.jpeg)"
            ),
        )

    # -----------------------------------------------------
    # VOICE RECORDING
    # -----------------------------------------------------

    def _choose_voice_recording(self):

        self._choose_file(
            source_type="voice_recording",
            title="Select Voice Recording",
            filters=(
                "Audio (*.wav *.mp3 *.m4a *.aac *.ogg)"
            ),
        )

    # -----------------------------------------------------
    # COMMON FILE SELECTION
    # -----------------------------------------------------

    def _choose_file(
        self,
        *,
        source_type: str,
        title: str,
        filters: str,
    ):

        path, _ = QFileDialog.getOpenFileName(
            self,
            title,
            str(Path.home()),
            filters,
        )

        if not path:
            return

        source = ImportSource(
            source_type=source_type,
            display_name=Path(path).name,
            file_path=path,
        )

        self.session.add_source(source)

        self._refresh_sources()

        QMessageBox.information(
            self,
            "Source Added",
            f"{Path(path).name} added to the import session.",
        )

    # -----------------------------------------------------
    # REFRESH SOURCE SUMMARY
    # -----------------------------------------------------

    def _refresh_sources(self):

        if not self.session.sources:

            self.source_summary.setText(
                "No sources added yet."
            )

            self.review_button.setEnabled(False)

            return

        counts = {}
        source_names = []

        for source in self.session.sources:

            counts[source.source_type] = (
                counts.get(source.source_type, 0) + 1
            )

            source_names.append(
                source.display_name
            )

        count_text = ", ".join(
            f"{count} {source_type.replace('_', ' ')}"
            for source_type, count in sorted(counts.items())
        )

        self.source_summary.setText(
            f"Sources in this import "
            f"({len(self.session.sources)}): "
            f"{count_text}\n"
            + " • ".join(source_names)
        )

        self.review_button.setEnabled(True)

    # -----------------------------------------------------
    # CLEAR IMPORT SESSION
    # -----------------------------------------------------

    def _reset_session(self):

        if not self.session.sources:
            return

        answer = QMessageBox.question(
            self,
            "Clear Import Session",
            "Are you sure you want to remove all sources "
            "from this import session?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        self.session = ImportSession()
        self.extracted_products = []


        self.table.setRowCount(0)

        self.grand_total_label.setText(
            "Grand Total: ₹ 0.00"
        )

        self._refresh_sources()

    # -----------------------------------------------------
    # CONTINUE TO REVIEW
    # -----------------------------------------------------
    def _continue_to_review(self):
        if not self.session.sources:
            QMessageBox.warning(
                self,
                "No Input Sources",
                "Please add at least one input source.",
            )
            return

        result = extract_import_sources(self.session.sources)
        self.extracted_products = result.products
        self.table.setRowCount(0)
        review_count = 0

        for product in self.extracted_products:
            row = self.table.rowCount()
            self.table.insertRow(row)

            barcode = product.barcode or "NOT DETECTED"
            quantity = (
                format(product.quantity, "f")
                if product.quantity is not None
                else "NOT DETECTED"
            )

            if len(product.mrp_values_paise) > 1:
                mrp = "CONFLICT - REVIEW"
            elif product.mrp_paise is None:
                mrp = "NOT DETECTED"
            else:
                mrp = f"₹ {product.mrp_paise / 100:.2f}"

            if product.needs_review:
                review_count += 1

            details = [
                f"Sources: {', '.join(product.source_names)}",
                f"Match method: {product.match_method or 'Not matched'}",
            ]
            if product.review_reasons:
                details.append("Review required:")
                details.extend(
                    f" - {reason}" for reason in product.review_reasons
                )
            else:
                details.append("No extraction warnings.")

            tooltip = "\n".join(details)
            values = [
                barcode,
                product.name,
                quantity,
                mrp,
            ]

            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(tooltip)
                self.table.setItem(row, column, item)

        # Display extraction summary.
        message_lines = [
            f"Product rows extracted: {len(self.extracted_products)}",
            f"Rows requiring review: {review_count}",
        ]

        if result.warnings:
            message_lines.append("\nWarnings:")
            message_lines.extend(
                f" - {warning}" for warning in result.warnings[:10]
            )
            if len(result.warnings) > 10:
                message_lines.append(
                    f" - And {len(result.warnings) - 10} more warnings."
                )

        if not self.extracted_products:
            QMessageBox.warning(
                self,
                "No Products Extracted",
                "\n".join(message_lines),
            )
            return

        if result.warnings or review_count:
            QMessageBox.warning(
                self,
                "Extraction Completed - Review Required",
                "\n".join(message_lines),
            )
        else:
            QMessageBox.information(
                self,
                "Extraction Completed",
                "\n".join(message_lines),
            )

