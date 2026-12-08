
from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from PySide6.QtCore import (
    Qt, QTimer, Signal, QPoint, QPointF, QRect, QRectF, QSizeF, QMarginsF, QStandardPaths
)
from PySide6.QtGui import (
    QGuiApplication, QFont, QFontMetricsF, QPageLayout, QPageSize, QPainter, QPen
)
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from local_storage.database import get_connection, transaction
from PySide6.QtPrintSupport import QPrinter
from desktop.services.product_service import find_product_by_barcode


INITIAL_ROWS = 12
ADD_ROWS_COUNT = 10
MINIMUM_EMPTY_ROWS = 3

# Optional business details shown in the receipt header. Fill these with the
# current store's own details; the reference receipt's details are not copied.
RECEIPT_STORE_NAME = "P.K.SUPER MARKET"
RECEIPT_GSTIN = "33ELOPK9077A1ZW"
RECEIPT_PHONE = "9176121814"
RECEIPT_ADDRESS = "Villar Road (Near sairan Mahal), Thanjavur"
RECEIPT_FSSAI_NUMBER = "12422020000279"


# =========================================================
# EDITABLE PRODUCT INPUT
# =========================================================

class ProductCellEditor(QLineEdit):
    """Editable billing cell with live, database-backed suggestions.

    Suggestions are refreshed as the cashier types. The suggestion panel is a
    normal, non-activating child of the main window (not a Qt.Popup), so
    clicking a suggestion does not take keyboard focus away from this editor.
    """

    product_selected = Signal(int, object)
    product_text_edited = Signal(int, int)
    focus_entered = Signal(int)
    status_message = Signal(str)

    def __init__(self, store_id: str, row: int, column: int, parent=None):
        super().__init__(parent)
        self.store_id = store_id
        self.row_number = row
        self.column_number = column
        self.products_by_id: dict[str, dict] = {}
        self.latest_query = ""
        self.popup = None
        self.suggestion_list = None

        self.setClearButtonEnabled(True)
        self.setPlaceholderText(
            "Type barcode or item code..."
            if column == 1
            else "Type product name..."
        )
        self.setStyleSheet("""
            QLineEdit {
                background-color: #303030;
                color: #f2f2f2;
                border: 1px solid #555555;
                border-radius: 3px;
                padding: 5px;
            }
            QLineEdit:focus {
                background-color: #303030;
                color: #f2f2f2;
                border: 1px solid #777777;
            }
        """)

        # A short debounce keeps local SQLite queries responsive while still
        # refreshing the list after practically every keystroke.
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(55)
        self.search_timer.timeout.connect(self._search_products)

        self.textEdited.connect(self._on_text_edited)
        self.returnPressed.connect(self._handle_enter)

    # -----------------------------------------------------
    # NON-ACTIVATING SUGGESTION PANEL
    # -----------------------------------------------------

    def _ensure_popup(self):
        if self.popup is not None:
            return

        # This is deliberately a normal child widget, not Qt.Popup. Qt.Popup
        # can grab input/focus and make further typing stop when the list opens.
        host = self.window()
        self.popup = QFrame(host)
        self.popup.setObjectName("productSuggestionPopup")
        self.popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.popup.setAttribute(
            Qt.WidgetAttribute.WA_ShowWithoutActivating,
            True,
        )
        self.popup.setStyleSheet("""
            QFrame#productSuggestionPopup {
                background-color: #303030;
                color: #ffffff;
                border: 1px solid #777777;
            }
            QListWidget {
                background-color: #303030;
                color: #ffffff;
                border: none;
                outline: none;
                padding: 3px;
            }
            QListWidget::item {
                min-height: 34px;
                padding: 6px;
                border-bottom: 1px solid #444444;
            }
            QListWidget::item:hover,
            QListWidget::item:selected {
                background-color: #454545;
                color: #ffffff;
            }
        """)

        layout = QVBoxLayout(self.popup)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)

        self.suggestion_list = QListWidget(self.popup)
        self.suggestion_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.suggestion_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.suggestion_list.setMouseTracking(True)
        self.suggestion_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.suggestion_list.itemClicked.connect(
            self._on_suggestion_clicked
        )
        layout.addWidget(self.suggestion_list)

    # -----------------------------------------------------
    # FOCUS AND TYPING
    # -----------------------------------------------------

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focus_entered.emit(self.row_number)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        # The panel and list have NoFocus, so clicking a suggestion does not
        # trigger this. Clicking a different control closes the old panel.
        QTimer.singleShot(0, self._hide_if_focus_moved_elsewhere)

    def _hide_if_focus_moved_elsewhere(self):
        focused = QApplication.focusWidget()
        if focused is not self:
            self._hide_popup()

    def _on_text_edited(self, text: str):
        self.product_text_edited.emit(self.row_number, self.column_number)
        self.search_timer.stop()
        self.latest_query = " ".join(text.split())

        if not self.latest_query:
            self._hide_popup()
            return

        # Every new character restarts the short timer. The editor retains
        # focus while the visible suggestions are refreshed underneath it.
        self.search_timer.start()

    # -----------------------------------------------------
    # PREFIX-BASED LIVE DATABASE SEARCH
    # -----------------------------------------------------

    @staticmethod
    def _escape_like(value: str) -> str:
        """Escape SQL LIKE metacharacters so typed text is treated literally."""
        return (
            value.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )

    def _search_products(self):
        query = self.latest_query.strip()
        if not query:
            self._hide_popup()
            return

        escaped = self._escape_like(query)
        name_prefix = escaped + "%"
        word_prefix = "% " + escaped + "%"
        code_prefix = escaped + "%"

        connection = None
        try:
            connection = get_connection()
            rows = connection.execute(
                r"""
                SELECT p.*, i.quantity_on_hand, i.reorder_level
                FROM products AS p
                JOIN inventory AS i ON i.product_id = p.product_id
                WHERE p.store_id = ?
                  AND p.is_active = 1
                  AND (
                        p.name LIKE ? ESCAPE '\' COLLATE NOCASE
                     OR p.name LIKE ? ESCAPE '\' COLLATE NOCASE
                     OR COALESCE(p.barcode, '') LIKE ? ESCAPE '\' COLLATE NOCASE
                     OR COALESCE(p.sku, '') LIKE ? ESCAPE '\' COLLATE NOCASE
                  )
                ORDER BY
                    CASE
                        WHEN p.name LIKE ? ESCAPE '\' COLLATE NOCASE THEN 0
                        WHEN COALESCE(p.barcode, '') LIKE ? ESCAPE '\' COLLATE NOCASE
                          OR COALESCE(p.sku, '') LIKE ? ESCAPE '\' COLLATE NOCASE THEN 1
                        WHEN p.name LIKE ? ESCAPE '\' COLLATE NOCASE THEN 2
                        ELSE 3
                    END,
                    p.name COLLATE NOCASE
                LIMIT 30
                """,
                (
                    self.store_id,
                    name_prefix,
                    word_prefix,
                    code_prefix,
                    code_prefix,
                    name_prefix,
                    code_prefix,
                    code_prefix,
                    word_prefix,
                ),
            ).fetchall()
            products = [dict(row) for row in rows]
        except Exception as exc:
            self._hide_popup()
            self.status_message.emit(
                f"Autocomplete database error: {exc}"
            )
            return
        finally:
            if connection is not None:
                connection.close()

        # Never show results for a previous query if another character was
        # typed while the lookup was being processed.
        if " ".join(self.text().split()) != self.latest_query:
            return

        self._ensure_popup()
        self.suggestion_list.clear()
        self.products_by_id.clear()

        for product in products:
            try:
                product_id = str(product["product_id"])
                product_name = str(product["name"])
                selling_price = (
                    Decimal(str(product["selling_price_paise"]))
                    / Decimal("100")
                )
                stock = product.get("quantity_on_hand", 0)
            except (KeyError, TypeError, ValueError, InvalidOperation):
                continue

            code = str(
                product.get("barcode")
                or product.get("sku")
                or "No code"
            )

            if self.column_number == 1:
                label = (
                    f"{code}  |  {product_name}  |  "
                    f"₹ {selling_price:,.2f}  |  Stock: {stock}"
                )
            else:
                label = (
                    f"{product_name}  |  {code}  |  "
                    f"₹ {selling_price:,.2f}  |  Stock: {stock}"
                )

            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, product_id)
            self.suggestion_list.addItem(item)
            self.products_by_id[product_id] = product

        if self.suggestion_list.count() == 0:
            self._hide_popup()
            self.status_message.emit(
                f"No saved products start with '{query}' or a word matching it."
            )
            return

        self._show_popup()
        self.status_message.emit(
            f"{self.suggestion_list.count()} matching saved product(s)."
        )

    # -----------------------------------------------------
    # SHOW PANEL BELOW EDITOR WITHOUT TAKING FOCUS
    # -----------------------------------------------------

    def _show_popup(self):
        if self.suggestion_list is None:
            return

        count = self.suggestion_list.count()
        if count == 0:
            self._hide_popup()
            return

        visible_rows = min(count, 8)
        row_height = max(36, self.suggestion_list.sizeHintForRow(0))
        popup_height = visible_rows * row_height + 10

        host = self.popup.parentWidget()
        if host is None:
            return

        anchor = self.mapToGlobal(QPoint(0, self.height()))
        screen = QGuiApplication.screenAt(anchor) or self.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()

        popup_width = max(440, self.width())
        x = anchor.x()
        y = anchor.y()

        if screen is not None:
            available = screen.availableGeometry()
            popup_width = min(popup_width, available.width())
            popup_height = min(popup_height, available.height())
            x = max(
                available.left(),
                min(x, available.right() - popup_width + 1),
            )

            if y + popup_height > available.bottom() + 1:
                above = self.mapToGlobal(QPoint(0, 0))
                y = above.y() - popup_height

            y = max(
                available.top(),
                min(y, available.bottom() - popup_height + 1),
            )

        local_position = host.mapFromGlobal(QPoint(x, y))
        self.popup.setGeometry(
            local_position.x(),
            local_position.y(),
            popup_width,
            popup_height,
        )
        self.suggestion_list.setCurrentRow(-1)
        self.popup.show()
        self.popup.raise_()

    def _hide_popup(self):
        if self.popup is not None and self.popup.isVisible():
            self.popup.hide()

    # -----------------------------------------------------
    # SELECT A SUGGESTION
    # -----------------------------------------------------

    def _on_suggestion_clicked(self, item):
        product_id = item.data(Qt.ItemDataRole.UserRole)
        product = self.products_by_id.get(str(product_id))
        if product is not None:
            self._select_product(product)

    def _select_product(self, product: dict):
        self.search_timer.stop()
        self._hide_popup()

        if self.column_number == 1:
            value = product.get("barcode") or product.get("sku") or ""
        else:
            value = product.get("name", "")

        self.setText(str(value))
        self.setCursorPosition(len(self.text()))
        self.product_selected.emit(self.row_number, product)

        # The no-focus panel normally leaves focus here already.
        if not self.hasFocus():
            self.setFocus(Qt.FocusReason.OtherFocusReason)

    # -----------------------------------------------------
    # KEYBOARD NAVIGATION
    # -----------------------------------------------------

    def keyPressEvent(self, event):
        key = event.key()

        if key == Qt.Key.Key_Escape and self.popup is not None and self.popup.isVisible():
            self._hide_popup()
            event.accept()
            return

        if self.popup is not None and self.popup.isVisible():
            count = self.suggestion_list.count()
            if key == Qt.Key.Key_Down:
                current = self.suggestion_list.currentRow()
                self.suggestion_list.setCurrentRow(min(current + 1, count - 1))
                event.accept()
                return

            if key == Qt.Key.Key_Up:
                current = self.suggestion_list.currentRow()
                self.suggestion_list.setCurrentRow(max(current - 1, 0))
                event.accept()
                return

            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                selected = self.suggestion_list.currentItem()
                if selected is None and count:
                    selected = self.suggestion_list.item(0)
                if selected is not None:
                    self._on_suggestion_clicked(selected)
                event.accept()
                return

        super().keyPressEvent(event)

    # -----------------------------------------------------
    # BARCODE SCANNER
    # -----------------------------------------------------

    def _handle_enter(self):
        if self.popup is not None and self.popup.isVisible():
            return
        if self.column_number != 1:
            return

        barcode = self.text().strip()
        if not barcode:
            return

        try:
            product = find_product_by_barcode(
                store_id=self.store_id,
                barcode=barcode,
            )
        except Exception as exc:
            self.status_message.emit(f"Barcode lookup failed: {exc}")
            return

        if product is not None:
            self._select_product(product)
        else:
            # Search code/SKU prefixes too, and keep the editor active.
            self.latest_query = barcode
            self.search_timer.start(0)

    def close_popup(self):
        self.search_timer.stop()
        self._hide_popup()


# =========================================================
# PAYMENT CONFIRMATION DIALOG
# =========================================================

class PaymentConfirmationDialog(QDialog):
    """Select payment method and, for cash, whether payment was received."""

    def __init__(self, total_paise: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Payment Confirmation")
        self.setModal(True)
        self.setMinimumWidth(390)

        root = QVBoxLayout(self)
        title = QLabel("Confirm Payment")
        title.setStyleSheet("font-size: 19px; font-weight: bold;")
        root.addWidget(title)

        total = QLabel(f"Amount Due: ₹ {total_paise / 100:,.2f}")
        total.setStyleSheet("font-size: 16px; font-weight: bold;")
        root.addWidget(total)

        method_group = QGroupBox("Payment Method")
        method_layout = QHBoxLayout(method_group)
        self.cash_radio = QRadioButton("Cash")
        self.upi_radio = QRadioButton("UPI")
        self.card_radio = QRadioButton("Card")
        self.cash_radio.setChecked(True)

        self.method_buttons = QButtonGroup(self)
        self.method_buttons.setExclusive(True)
        for button in (self.cash_radio, self.upi_radio, self.card_radio):
            self.method_buttons.addButton(button)
            method_layout.addWidget(button)
        root.addWidget(method_group)

        self.cash_status_group = QGroupBox("Cash Payment Status")
        status_layout = QHBoxLayout(self.cash_status_group)
        self.paid_radio = QRadioButton("Paid")
        self.not_paid_radio = QRadioButton("Not Paid")
        self.paid_radio.setChecked(True)
        self.status_buttons = QButtonGroup(self)
        self.status_buttons.setExclusive(True)
        self.status_buttons.addButton(self.paid_radio)
        self.status_buttons.addButton(self.not_paid_radio)
        status_layout.addWidget(self.paid_radio)
        status_layout.addWidget(self.not_paid_radio)
        root.addWidget(self.cash_status_group)

        self.method_note = QLabel(
            "UPI/Card will be recorded as paid when you confirm this dialog."
        )
        self.method_note.setWordWrap(True)
        root.addWidget(self.method_note)

        self.cash_radio.toggled.connect(self._update_cash_status_visibility)
        self._update_cash_status_visibility()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("OK — Continue")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.setStyleSheet("""
            QDialog { background: #252525; color: #f2f2f2; }
            QGroupBox { border: 1px solid #555; border-radius: 5px; margin-top: 8px; padding: 8px; }
            QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }
            QRadioButton { color: #f8fafc; spacing: 9px; padding: 5px 7px; }
            QRadioButton:checked { color: #93c5fd; font-weight: bold; }
            QRadioButton::indicator {
                width: 19px; height: 19px; border-radius: 9px;
                border: 2px solid #e2e8f0; background-color: #f8fafc;
            }
            QRadioButton::indicator:hover { border: 2px solid #60a5fa; }
            QRadioButton::indicator:checked {
                background-color: #2563eb; border: 5px solid #bfdbfe;
            }
            QPushButton { background: #2563eb; color: white; border: none; border-radius: 4px; padding: 8px 14px; }
            QPushButton:hover { background: #1d4ed8; }
        """)

    def _update_cash_status_visibility(self, *_):
        is_cash = self.cash_radio.isChecked()
        self.cash_status_group.setVisible(is_cash)
        self.method_note.setVisible(not is_cash)

    def selection(self) -> tuple[str, bool]:
        if self.cash_radio.isChecked():
            return "cash", self.paid_radio.isChecked()
        if self.upi_radio.isChecked():
            return "upi", True
        return "card", True


# =========================================================
# BILLING SCREEN
# =========================================================

class BillingScreen(QWidget):

    def __init__(
        self,
        tenant_id: str,
        store_id: str,
        parent=None,
    ):

        super().__init__(parent)

        self.tenant_id = tenant_id
        self.store_id = store_id

        self.row_products = {}
        self.last_valid_values = {}

        self.active_row = 0
        self._updating_table = False

        self.input_row_count = 0
        self.bill_processed = False
        self.last_completed_receipt = None
        self._selected_history_sale_id = None

        self._create_new_bill_identity()
        self._build_ui()
        self._initialize_rows()
        self._load_bill_history()
        self._refresh_totals()

    # =====================================================
    # BILL ID
    # =====================================================

    def _create_new_bill_identity(self):

        now = datetime.now().astimezone()

        self.bill_id = (
            f"RS-{now:%Y%m%d-%H%M%S}-"
            f"{uuid.uuid4().hex[:8].upper()}"
        )

        self.bill_datetime = now.strftime(
            "%d-%m-%Y %I:%M:%S %p"
        )

    # =====================================================
    # BUILD UI
    # =====================================================

    def _build_ui(self):

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        heading = QLabel("Customer Billing")
        heading.setStyleSheet(
            "font-size: 25px; font-weight: bold;"
        )

        root.addWidget(heading)

        # Header.

        header = QHBoxLayout()

        identity_group = QGroupBox("Current Bill")
        identity_layout = QGridLayout(identity_group)

        identity_layout.addWidget(
            QLabel("Bill ID"), 0, 0
        )

        self.bill_id_label = QLabel(self.bill_id)
        self.bill_id_label.setStyleSheet(
            "font-weight: bold;"
        )

        identity_layout.addWidget(
            self.bill_id_label, 0, 1
        )

        identity_layout.addWidget(
            QLabel("Date & Time"), 1, 0
        )

        self.datetime_label = QLabel(
            self.bill_datetime
        )

        identity_layout.addWidget(
            self.datetime_label, 1, 1
        )

        header.addWidget(identity_group, 2)

        payment_group = QGroupBox("Payment Method")
        payment_layout = QHBoxLayout(payment_group)

        self.cash_radio = QRadioButton("Cash")
        self.upi_radio = QRadioButton("UPI")
        self.card_radio = QRadioButton("Card")

        self.cash_radio.setChecked(True)

        self.payment_group = QButtonGroup(self)

        self.payment_group.addButton(self.cash_radio)
        self.payment_group.addButton(self.upi_radio)
        self.payment_group.addButton(self.card_radio)

        payment_layout.addWidget(self.cash_radio)
        payment_layout.addWidget(self.upi_radio)
        payment_layout.addWidget(self.card_radio)

        header.addWidget(payment_group, 1)

        root.addLayout(header)

        # Main table.

        table_title = QLabel(
            "Current Bill Items"
        )

        table_title.setStyleSheet(
            "font-size: 17px; font-weight: bold;"
        )

        root.addWidget(table_title)

        self.bill_table = QTableWidget(0, 7)

        self.bill_table.setHorizontalHeaderLabels([
            "No.",
            "Item Code",
            "Item Name",
            "Selling Price (₹)",
            "Qty",
            "Discount (₹)",
            "Total (₹)",
        ])

        # Prevent selection background colour changes.
        self.bill_table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )

        self.bill_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )

        self.bill_table.setAlternatingRowColors(False)
        self.bill_table.setSortingEnabled(False)

        self.bill_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )

        self.bill_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        root.addWidget(self.bill_table, 5)

        self.status_label = QLabel(
            "Click an Item Code or Item Name cell and start typing. "
            "Suggestions are retrieved from your saved products."
        )

        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        # Previous billing history.

        history_title = QLabel(
            "Previous Billing History"
        )

        history_title.setStyleSheet(
            "font-size: 17px; font-weight: bold;"
        )

        root.addWidget(history_title)

        self.history_table = QTableWidget(0, 5)

        self.history_table.setHorizontalHeaderLabels([
            "Bill ID",
            "Date & Time",
            "Payment",
            "Total",
            "Status",
        ])

        self.history_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )

        self.history_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )

        self.history_table.setAlternatingRowColors(True)

        self.history_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        self.history_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.history_table.cellClicked.connect(
            self._on_history_cell_clicked
        )

        root.addWidget(self.history_table, 2)

        # Actions.

        actions = QHBoxLayout()

        self.remove_button = QPushButton(
            "Remove Selected Item"
        )

        self.clear_button = QPushButton(
            "Clear Current Bill"
        )

        actions.addWidget(self.remove_button)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)

        root.addLayout(actions)

        # Footer.

        footer = QHBoxLayout()

        self.subtotal_label = QLabel(
            "Subtotal: ₹ 0.00"
        )

        self.discount_label = QLabel(
            "Discount: ₹ 0.00"
        )

        self.grand_total_label = QLabel(
            "Grand Total: ₹ 0.00"
        )

        self.grand_total_label.setStyleSheet(
            "font-size: 19px; font-weight: bold;"
        )

        self.print_button = QPushButton("Download Bill")
        self.print_button.setMinimumWidth(125)

        self.new_bill_button = QPushButton(
            "New Bill"
        )

        footer.addWidget(self.subtotal_label)
        footer.addWidget(self.discount_label)
        footer.addStretch(1)
        footer.addWidget(self.grand_total_label)
        footer.addWidget(self.print_button)
        footer.addWidget(self.new_bill_button)

        root.addLayout(footer)

        self.remove_button.clicked.connect(
            self._remove_selected_line
        )

        self.clear_button.clicked.connect(
            self._clear_current_bill
        )

        self.new_bill_button.clicked.connect(
            self._start_new_bill
        )

        self.print_button.clicked.connect(
            self._handle_download_bill
        )

        self.setStyleSheet("""
            QWidget {
                background-color: #1e1e1e;
                color: #f2f2f2;
                font-size: 13px;
            }

            QGroupBox {
                border: 1px solid #555555;
                border-radius: 5px;
                margin-top: 8px;
                padding: 8px;
                font-weight: bold;
            }

            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 4px;
            }

            QRadioButton {
                color: #f8fafc;
                spacing: 9px;
                padding: 5px 7px;
            }

            QRadioButton:checked {
                color: #93c5fd;
                font-weight: bold;
            }

            QRadioButton::indicator {
                width: 19px;
                height: 19px;
                border-radius: 9px;
                border: 2px solid #e2e8f0;
                background-color: #f8fafc;
            }

            QRadioButton::indicator:hover {
                border: 2px solid #60a5fa;
            }

            QRadioButton::indicator:checked {
                background-color: #2563eb;
                border: 5px solid #bfdbfe;
            }

            QTableWidget {
                background-color: #252525;
                alternate-background-color: #252525;
                gridline-color: #444444;
                selection-background-color: #252525;
                selection-color: #f2f2f2;
            }

            QTableWidget::item:selected {
                background-color: #252525;
                color: #f2f2f2;
            }

            QHeaderView::section {
                background-color: #353535;
                padding: 8px;
                border: none;
                font-weight: bold;
            }

            QPushButton {
                background-color: #2563eb;
                color: white;
                border: none;
                border-radius: 5px;
                padding: 9px 12px;
            }

            QPushButton:hover {
                background-color: #1d4ed8;
            }
        """)

    # =====================================================
    # TABLE ROWS
    # =====================================================

    def _make_item(self, text="", editable=False):

        item = QTableWidgetItem(text)

        flags = (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
        )

        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable

        item.setFlags(flags)

        return item

    def _initialize_rows(self):

        self.bill_table.setRowCount(0)
        self.input_row_count = 0

        self._insert_input_rows(INITIAL_ROWS)
        self._append_plus_row()

    def _insert_input_rows(self, count):

        # Remove the existing plus row before inserting.
        if self.bill_table.rowCount() > self.input_row_count:
            self.bill_table.removeRow(self.input_row_count)

        for _ in range(count):
            self._append_input_row()

        self._append_plus_row()

    def _append_input_row(self):

        row = self.input_row_count

        self.bill_table.insertRow(row)

        self.input_row_count += 1

        number = self._make_item(str(row + 1))

        self.bill_table.setItem(
            row, 0, number
        )

        # Permanently editable product code cell.

        code_editor = ProductCellEditor(
            self.store_id,
            row,
            1,
            self.bill_table,
        )

        code_editor.product_selected.connect(
            self._assign_product_to_row
        )

        code_editor.product_text_edited.connect(
            self._on_product_text_edited
        )

        code_editor.focus_entered.connect(
            self._set_active_row
        )

        code_editor.status_message.connect(
            self._show_status
        )

        self.bill_table.setCellWidget(
            row, 1, code_editor
        )

        # Permanently editable product name cell.

        name_editor = ProductCellEditor(
            self.store_id,
            row,
            2,
            self.bill_table,
        )

        name_editor.product_selected.connect(
            self._assign_product_to_row
        )

        name_editor.product_text_edited.connect(
            self._on_product_text_edited
        )

        name_editor.focus_entered.connect(
            self._set_active_row
        )

        name_editor.status_message.connect(
            self._show_status
        )

        self.bill_table.setCellWidget(
            row, 2, name_editor
        )

        # No dash placeholders. Price appears after product selection.

        self.bill_table.setItem(
            row, 3, self._make_item("")
        )

        # Quantity editor.

        quantity = QLineEdit("1")
        quantity.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        quantity.focusInEvent = self._make_focus_handler(
            quantity,
            row,
        )

        quantity.editingFinished.connect(
            lambda r=row, e=quantity:
                self._update_quantity(r, e)
        )

        self.bill_table.setCellWidget(
            row, 4, quantity
        )

        # Discount editor.

        discount = QLineEdit("0.00")
        discount.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        discount.focusInEvent = self._make_focus_handler(
            discount,
            row,
        )

        discount.editingFinished.connect(
            lambda r=row, e=discount:
                self._update_discount(r, e)
        )

        self.bill_table.setCellWidget(
            row, 5, discount
        )

        # Calculated total; initially blank.

        self.bill_table.setItem(
            row, 6, self._make_item("")
        )

        self.bill_table.setRowHeight(row, 36)

        self._style_row_editors(row)

    def _make_focus_handler(self, editor, row):

        original = editor.focusInEvent

        def handler(event):
            original(event)
            self._set_active_row(row)

        return handler

    def _style_row_editors(self, row):

        for column in (4, 5):

            editor = self.bill_table.cellWidget(
                row,
                column,
            )

            if editor:

                editor.setStyleSheet("""
                    QLineEdit {
                        background-color: #303030;
                        color: #f2f2f2;
                        border: 1px solid #555555;
                        border-radius: 3px;
                        padding: 4px;
                    }

                    QLineEdit:focus {
                        background-color: #303030;
                        color: #f2f2f2;
                        border: 1px solid #555555;
                    }
                """)

    def _append_plus_row(self):

        plus_row = self.bill_table.rowCount()

        self.bill_table.insertRow(plus_row)

        plus_button = QPushButton("+")

        plus_button.setFixedSize(30, 24)
        plus_button.setToolTip(
            "Add ten more editable billing rows"
        )

        plus_button.setStyleSheet("""
            QPushButton {
                background-color: #2563eb;
                color: white;
                border: none;
                border-radius: 12px;
                font-size: 17px;
                font-weight: bold;
                padding: 0;
            }
            QPushButton:hover {
                background-color: #1d4ed8;
            }
        """)

        plus_button.clicked.connect(
            self._add_more_rows
        )

        self.bill_table.setCellWidget(
            plus_row,
            0,
            plus_button,
        )

        for column in range(1, 7):

            self.bill_table.setItem(
                plus_row,
                column,
                self._make_item(""),
            )

        self.bill_table.setRowHeight(
            plus_row,
            36,
        )

    def _add_more_rows(self):

        self._insert_input_rows(
            ADD_ROWS_COUNT
        )

        self._show_status(
            f"{ADD_ROWS_COUNT} additional editable rows added."
        )

    # =====================================================
    # ACTIVE ROW
    # =====================================================

    def _set_active_row(self, row):

        self.active_row = row
        self._clear_history_selection()

    # =====================================================
    # READ CELL VALUES
    # =====================================================

    def _quantity_editor(self, row):

        return self.bill_table.cellWidget(
            row,
            4,
        )

    def _discount_editor(self, row):

        return self.bill_table.cellWidget(
            row,
            5,
        )

    def _read_quantity(self, row):

        editor = self._quantity_editor(row)

        if editor is None:
            return Decimal("1")

        try:

            value = Decimal(
                editor.text().strip() or "1"
            )

            if value.is_finite() and value > 0:
                return value

        except InvalidOperation:
            pass

        return Decimal("1")

    def _read_discount(self, row):

        editor = self._discount_editor(row)

        if editor is None:
            return 0

        try:

            amount = Decimal(
                editor.text().strip().replace(",", "") or "0"
            )

            if not amount.is_finite() or amount < 0:
                return 0

            return int(
                (amount * 100).quantize(
                    Decimal("1"),
                    rounding=ROUND_HALF_UP,
                )
            )

        except InvalidOperation:
            return 0

    # =====================================================
    # PRODUCT TEXT EDITED
    # =====================================================

    def _on_product_text_edited(
        self,
        row,
        column,
    ):

        if row not in self.row_products:
            return

        # Once a cashier edits the product identity,
        # invalidate the old product until a new match is selected.

        self.row_products.pop(row, None)
        self.last_valid_values.pop(row, None)

        self._set_cell_text(row, 3, "")
        self._set_cell_text(row, 6, "")

        self._refresh_totals()

    # =====================================================
    # CELL DISPLAY
    # =====================================================

    def _set_cell_text(
        self,
        row,
        column,
        text,
    ):

        item = self.bill_table.item(
            row,
            column,
        )

        if item is None:

            self.bill_table.setItem(
                row,
                column,
                self._make_item(text),
            )

        else:
            item.setText(text)

    # =====================================================
    # PRODUCT SELECTION
    # =====================================================

    def _assign_product_to_row(
        self,
        row,
        product,
    ):

        if row < 0 or row >= self.input_row_count:
            return

        try:

            product_id = product["product_id"]

            price_paise = int(
                product["selling_price_paise"]
            )

            available_stock = Decimal(
                str(product.get("quantity_on_hand", 0))
            )

            if (
                not available_stock.is_finite()
                or available_stock < 0
            ):
                raise ValueError("Invalid stock quantity.")

        except (
            KeyError,
            TypeError,
            ValueError,
            InvalidOperation,
        ):

            QMessageBox.warning(
                self,
                "Invalid Product",
                "This product has invalid price or stock information.",
            )

            return

        quantity = self._read_quantity(row)
        discount = self._read_discount(row)

        # Check whether this product is already in another row.

        existing_row = next(
            (
                other_row
                for other_row, other_product in self.row_products.items()
                if (
                    other_row != row
                    and other_product["product_id"] == product_id
                )
            ),
            None,
        )

        if existing_row is not None:

            old_quantity = self._read_quantity(
                existing_row
            )

            combined_quantity = old_quantity + quantity

            if combined_quantity > available_stock:

                QMessageBox.warning(
                    self,
                    "Insufficient Stock",
                    f"Product: {product['name']}\n"
                    f"Available stock: {available_stock}\n"
                    f"Requested combined quantity: {combined_quantity}",
                )

                return

            existing_discount = self._read_discount(
                existing_row
            )

            self._updating_table = True

            try:

                self._quantity_editor(
                    existing_row
                ).setText(
                    format(combined_quantity, "f")
                )

                self._discount_editor(
                    existing_row
                ).setText(
                    f"{(existing_discount + discount) / 100:.2f}"
                )

                self._clear_row(row)

            finally:
                self._updating_table = False

            self._remember_valid_values(existing_row)
            self._refresh_row_total(existing_row)

            self._ensure_empty_rows()
            self._refresh_totals()

            self._show_status(
                f"Duplicate product detected. "
                f"Quantity updated in the existing {product['name']} row."
            )

            return

        if quantity > available_stock:

            QMessageBox.warning(
                self,
                "Insufficient Stock",
                f"Available stock: {available_stock}\n"
                f"Requested quantity: {quantity}",
            )

            return

        gross = self._calculate_gross(
            quantity,
            price_paise,
        )

        if discount > gross:

            QMessageBox.warning(
                self,
                "Invalid Discount",
                "Discount cannot exceed the product line amount.",
            )

            return

        self.row_products[row] = product

        self._updating_table = True

        try:

            code_editor = self.bill_table.cellWidget(
                row,
                1,
            )

            name_editor = self.bill_table.cellWidget(
                row,
                2,
            )

            code_editor.setText(
                product.get("barcode")
                or product.get("sku")
                or ""
            )

            name_editor.setText(
                product["name"]
            )

            self._set_cell_text(
                row,
                3,
                f"{price_paise / 100:.2f}",
            )

        finally:
            self._updating_table = False

        self._remember_valid_values(row)

        self._refresh_row_total(row)

        self._ensure_empty_rows()
        self._refresh_totals()

        self._show_status(
            f"Product selected: {product['name']}. "
            f"Available stock: {available_stock}."
        )

    def _clear_row(self, row):

        self.row_products.pop(row, None)
        self.last_valid_values.pop(row, None)

        code_editor = self.bill_table.cellWidget(row, 1)
        name_editor = self.bill_table.cellWidget(row, 2)

        if code_editor:
            code_editor.clear()

        if name_editor:
            name_editor.clear()

        self._set_cell_text(row, 3, "")

        self._quantity_editor(row).setText("1")
        self._discount_editor(row).setText("0.00")

        self._set_cell_text(row, 6, "")

    # =====================================================
    # EMPTY ROW BUFFER
    # =====================================================

    def _is_row_empty(self, row):

        if row in self.row_products:
            return False

        code_editor = self.bill_table.cellWidget(row, 1)
        name_editor = self.bill_table.cellWidget(row, 2)

        code = (
            code_editor.text().strip()
            if code_editor else ""
        )

        name = (
            name_editor.text().strip()
            if name_editor else ""
        )

        return not code and not name

    def _ensure_empty_rows(self):

        blank_count = sum(
            1
            for row in range(self.input_row_count)
            if self._is_row_empty(row)
        )

        if blank_count < MINIMUM_EMPTY_ROWS:

            self._insert_input_rows(
                ADD_ROWS_COUNT
            )

    # =====================================================
    # QUANTITY AND DISCOUNT
    # =====================================================

    def _remember_valid_values(self, row):

        self.last_valid_values[row] = {
            "quantity": self._read_quantity(row),
            "discount": self._read_discount(row),
        }

    def _restore_values(self, row):

        previous = self.last_valid_values.get(
            row,
            {
                "quantity": Decimal("1"),
                "discount": 0,
            },
        )

        self._updating_table = True

        try:

            self._quantity_editor(row).setText(
                format(previous["quantity"], "f")
            )

            self._discount_editor(row).setText(
                f"{previous['discount'] / 100:.2f}"
            )

        finally:
            self._updating_table = False

        self._refresh_row_total(row)
        self._refresh_totals()

    def _update_quantity(self, row, editor):

        if self._updating_table:
            return

        product = self.row_products.get(row)

        if product is None:
            return

        try:

            quantity = Decimal(
                editor.text().strip()
            )

            if not quantity.is_finite() or quantity <= 0:
                raise InvalidOperation

        except (InvalidOperation, ValueError):

            QMessageBox.warning(
                self,
                "Invalid Quantity",
                "Enter a quantity greater than zero.",
            )

            self._restore_values(row)
            return

        stock = Decimal(
            str(product.get("quantity_on_hand", 0))
        )

        if quantity > stock:

            QMessageBox.warning(
                self,
                "Insufficient Stock",
                f"Available stock: {stock}",
            )

            self._restore_values(row)
            return

        gross = self._calculate_gross(
            quantity,
            int(product["selling_price_paise"]),
        )

        if self._read_discount(row) > gross:

            QMessageBox.warning(
                self,
                "Invalid Quantity",
                "The current discount exceeds the new line amount.",
            )

            self._restore_values(row)
            return

        self._remember_valid_values(row)
        self._refresh_row_total(row)
        self._refresh_totals()

    def _update_discount(self, row, editor):

        if self._updating_table:
            return

        if row not in self.row_products:
            return

        try:

            amount = Decimal(
                editor.text().strip().replace(",", "")
            )

            if not amount.is_finite() or amount < 0:
                raise InvalidOperation

            discount = int(
                (amount * 100).quantize(
                    Decimal("1"),
                    rounding=ROUND_HALF_UP,
                )
            )

        except (InvalidOperation, ValueError):

            QMessageBox.warning(
                self,
                "Invalid Discount",
                "Enter a valid non-negative discount.",
            )

            self._restore_values(row)
            return

        product = self.row_products[row]

        gross = self._calculate_gross(
            self._read_quantity(row),
            int(product["selling_price_paise"]),
        )

        if discount > gross:

            QMessageBox.warning(
                self,
                "Invalid Discount",
                "Discount cannot exceed the line amount.",
            )

            self._restore_values(row)
            return

        self._remember_valid_values(row)
        self._refresh_row_total(row)
        self._refresh_totals()

    # =====================================================
    # CALCULATIONS
    # =====================================================

    @staticmethod
    def _calculate_gross(
        quantity: Decimal,
        price_paise: int,
    ) -> int:

        return int(
            (
                quantity * Decimal(price_paise)
            ).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
        )

    def _refresh_row_total(self, row):

        product = self.row_products.get(row)

        if product is None:
            self._set_cell_text(row, 6, "")
            return

        gross = self._calculate_gross(
            self._read_quantity(row),
            int(product["selling_price_paise"]),
        )

        total = max(
            0,
            gross - self._read_discount(row),
        )

        self._set_cell_text(
            row,
            6,
            f"{total / 100:,.2f}",
        )

    def _refresh_totals(self):

        subtotal = 0
        discount = 0

        for row, product in self.row_products.items():

            quantity = self._read_quantity(row)
            row_discount = self._read_discount(row)

            gross = self._calculate_gross(
                quantity,
                int(product["selling_price_paise"]),
            )

            subtotal += gross
            discount += row_discount

        grand_total = max(
            0,
            subtotal - discount,
        )

        self.subtotal_label.setText(
            f"Subtotal: ₹ {subtotal / 100:,.2f}"
        )

        self.discount_label.setText(
            f"Discount: ₹ {discount / 100:,.2f}"
        )

        self.grand_total_label.setText(
            f"Grand Total: ₹ {grand_total / 100:,.2f}"
        )

    # =====================================================
    # REMOVE ITEM
    # =====================================================

    def _remove_selected_line(self):

        row = self.active_row

        if row not in self.row_products:

            QMessageBox.information(
                self,
                "Select Product",
                "Click a product's row first.",
            )

            return

        self._updating_table = True

        try:
            self._clear_row(row)
        finally:
            self._updating_table = False

        self._refresh_totals()
        self._show_status("Product removed from the current bill.")

    # =====================================================
    # CLEAR CURRENT BILL
    # =====================================================

    def _clear_current_bill(self):

        if not self.row_products:
            return

        answer = QMessageBox.question(
            self,
            "Clear Current Bill",
            "Remove all products from this uncompleted bill?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        self.row_products.clear()
        self.last_valid_values.clear()

        self._initialize_rows()
        self._refresh_totals()

        self._show_status("Current bill cleared.")

    # =====================================================
    # NEW BILL
    # =====================================================

    def _start_new_bill(self):

        if self.row_products:

            answer = QMessageBox.question(
                self,
                "New Bill",
                "The current bill contains products. "
                "Clear it and start a new bill?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if answer != QMessageBox.StandardButton.Yes:
                return

        self.row_products.clear()
        self.last_valid_values.clear()
        self.bill_processed = False
        self.last_completed_receipt = None
        self._clear_history_selection()
        self.print_button.setText("Download Bill")

        self._create_new_bill_identity()

        self.bill_id_label.setText(self.bill_id)
        self.datetime_label.setText(self.bill_datetime)

        self.cash_radio.setChecked(True)

        self._initialize_rows()
        self._refresh_totals()

        self._show_status("New bill started.")

    # =====================================================
    # PAYMENT, SALE RECORDING AND PDF RECEIPT DOWNLOAD
    # =====================================================

    def _collect_bill_lines(self):
        """Validate and snapshot every selected product row for PDF export."""
        lines = []

        for row in range(self.input_row_count):
            code_editor = self.bill_table.cellWidget(row, 1)
            name_editor = self.bill_table.cellWidget(row, 2)
            code_text = code_editor.text().strip() if code_editor else ""
            name_text = name_editor.text().strip() if name_editor else ""
            product = self.row_products.get(row)

            if product is None:
                if code_text or name_text:
                    raise ValueError(
                        f"Row {row + 1} contains '{name_text or code_text}' "
                        "but no saved product was selected from autocomplete."
                    )
                continue

            quantity_editor = self._quantity_editor(row)
            discount_editor = self._discount_editor(row)
            try:
                quantity = Decimal(quantity_editor.text().strip())
                discount_amount = Decimal(
                    discount_editor.text().strip().replace(",", "") or "0"
                )
            except (InvalidOperation, AttributeError, ValueError):
                raise ValueError(f"Enter a valid quantity and discount in row {row + 1}.")

            if not quantity.is_finite() or quantity <= 0:
                raise ValueError(f"Quantity in row {row + 1} must be greater than zero.")
            if not discount_amount.is_finite() or discount_amount < 0:
                raise ValueError(f"Discount in row {row + 1} cannot be negative.")

            unit_price_paise = int(product["selling_price_paise"])
            saved_mrp = product.get("purchase_price_paise")
            mrp_paise = (
                int(saved_mrp)
                if saved_mrp is not None
                else unit_price_paise
            )
            gross_paise = self._calculate_gross(quantity, unit_price_paise)
            discount_paise = int(
                (discount_amount * Decimal("100")).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                )
            )
            if discount_paise > gross_paise:
                raise ValueError(
                    f"Discount in row {row + 1} exceeds the product line amount."
                )

            lines.append({
                "product_id": str(product["product_id"]),
                "name": str(product["name"]),
                "barcode": product.get("barcode") or product.get("sku"),
                "quantity": quantity,
                "mrp_paise": mrp_paise,
                "unit_price_paise": unit_price_paise,
                "gross_paise": gross_paise,
                "discount_paise": discount_paise,
                "line_total_paise": gross_paise - discount_paise,
            })

        if not lines:
            raise ValueError("Add at least one product before downloading the bill.")

        subtotal_paise = sum(line["gross_paise"] for line in lines)
        discount_paise = sum(line["discount_paise"] for line in lines)
        total_paise = subtotal_paise - discount_paise
        if total_paise <= 0:
            raise ValueError("Grand total must be greater than ₹0.00 to complete payment.")

        return {
            "lines": lines,
            "subtotal_paise": subtotal_paise,
            "discount_paise": discount_paise,
            "total_paise": total_paise,
            "total_quantity": sum((line["quantity"] for line in lines), Decimal("0")),
        }

    def _record_paid_sale(self, bill: dict, payment_method: str):
        """Save sale/payment and deduct stock in one SQLite transaction."""
        sale_id = str(uuid.uuid4())
        occurred_at = datetime.now().astimezone().isoformat(timespec="seconds")

        with transaction() as connection:
            store = connection.execute(
                "SELECT tenant_id, name FROM stores WHERE store_id = ?",
                (self.store_id,),
            ).fetchone()
            if store is None or store["tenant_id"] != self.tenant_id:
                raise ValueError("The active store does not belong to this business.")

            # Validate every saved item and its live stock before changing any row.
            for line in bill["lines"]:
                current = connection.execute(
                    """
                    SELECT p.name, p.barcode, p.selling_price_paise,
                           i.quantity_on_hand
                    FROM products AS p
                    JOIN inventory AS i ON i.product_id = p.product_id
                    WHERE p.product_id = ? AND p.store_id = ? AND p.is_active = 1
                    """,
                    (line["product_id"], self.store_id),
                ).fetchone()
                if current is None:
                    raise ValueError(f"Product '{line['name']}' is no longer available in this store.")
                if int(current["selling_price_paise"]) != line["unit_price_paise"]:
                    raise ValueError(
                        f"Selling price for '{line['name']}' changed. Remove and select it again before downloading the receipt."
                    )
                if Decimal(str(current["quantity_on_hand"])) < line["quantity"]:
                    raise ValueError(
                        f"Insufficient current stock for '{line['name']}'. "
                        f"Available: {current['quantity_on_hand']}, required: {line['quantity']}."
                    )

            connection.execute(
                """
                INSERT INTO sales (
                    sale_id, tenant_id, store_id, invoice_number,
                    subtotal_paise, discount_paise, tax_paise, total_paise,
                    status, occurred_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 'completed', ?)
                """,
                (
                    sale_id, self.tenant_id, self.store_id, self.bill_id,
                    bill["subtotal_paise"], bill["discount_paise"],
                    bill["total_paise"], occurred_at,
                ),
            )

            for line in bill["lines"]:
                quantity_float = float(line["quantity"])
                updated = connection.execute(
                    """
                    UPDATE inventory
                    SET quantity_on_hand = quantity_on_hand - ?,
                        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE product_id = ? AND quantity_on_hand >= ?
                    """,
                    (quantity_float, line["product_id"], quantity_float),
                )
                if updated.rowcount != 1:
                    raise ValueError(
                        f"Stock changed while completing '{line['name']}'. No sale was saved."
                    )

                connection.execute(
                    """
                    INSERT INTO sale_items (
                        sale_item_id, sale_id, product_id, product_name_snapshot,
                        barcode_snapshot, quantity, unit_price_paise,
                        discount_paise, tax_paise, line_total_paise
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        str(uuid.uuid4()), sale_id, line["product_id"],
                        line["name"], line["barcode"], quantity_float,
                        line["unit_price_paise"], line["discount_paise"],
                        line["line_total_paise"],
                    ),
                )

                connection.execute(
                    """
                    INSERT INTO inventory_movements (
                        movement_id, product_id, store_id, movement_type,
                        quantity_delta, reference_type, reference_id
                    ) VALUES (?, ?, ?, 'sale', ?, 'sale', ?)
                    """,
                    (
                        str(uuid.uuid4()), line["product_id"], self.store_id,
                        -quantity_float, sale_id,
                    ),
                )

            connection.execute(
                """
                INSERT INTO payments (payment_id, sale_id, method, amount_paise)
                VALUES (?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), sale_id, payment_method, bill["total_paise"]),
            )

            connection.execute(
                """
                INSERT INTO audit_log (
                    audit_id, tenant_id, store_id, actor_id,
                    action, entity_type, entity_id, details_json
                ) VALUES (?, ?, ?, NULL, 'sale_completed', 'sale', ?, ?)
                """,
                (
                    str(uuid.uuid4()), self.tenant_id, self.store_id, sale_id,
                    json.dumps({
                        "invoice_number": self.bill_id,
                        "payment_method": payment_method,
                        "total_paise": bill["total_paise"],
                        "items": len(bill["lines"]),
                    }),
                ),
            )

        return sale_id, occurred_at, store["name"]

    def _make_receipt_data(self, bill: dict, payment_method: str, paid: bool,
                           store_name: str, sale_id: str | None = None,
                           occurred_at: str | None = None):
        return {
            "store_name": store_name,
            "bill_id": self.bill_id,
            "bill_datetime": self.bill_datetime,
            "printed_datetime": datetime.now().astimezone().strftime("%d-%m-%Y %I:%M:%S %p"),
            "payment_method": payment_method.upper(),
            "payment_status": "PAID" if paid else "NOT PAID",
            "receipt_title": "CASH SALES" if paid else "ESTIMATE / PAYMENT PENDING",
            "lines": [dict(line) for line in bill["lines"]],
            "subtotal_paise": bill["subtotal_paise"],
            "discount_paise": bill["discount_paise"],
            "total_paise": bill["total_paise"],
            "total_quantity": bill["total_quantity"],
            "sale_id": sale_id,
            "occurred_at": occurred_at,
        }

    @staticmethod
    def _money(paise: int) -> str:
        return f"₹ {paise / 100:,.2f}"

    def _build_receipt_drawing_ops(self, receipt: dict, width: float):
        """Build a 576-dot-wide, 203-DPI thermal receipt drawing.

        Coordinates are device dots, not points. An 80 mm roll is 640 dots
        wide at 203 DPI; the printable content is exactly 576 dots with
        32-dot (4 mm) margins on both sides. Each numeric column has a fixed
        rectangle and right alignment. Product names wrap only inside Item.
        """
        DPI = 203
        DOTS_PER_MM = DPI / 25.4
        operations = []
        y = 0.0

        def pt(value: float) -> int:
            return max(1, int(round(value * DPI / 72.0)))

        def font_for(text: str, family: str, size_pt: float, bold: bool,
                     max_width: float) -> QFont:
            pixel_size = pt(size_pt)
            while pixel_size >= pt(4.2):
                font = QFont(family)
                font.setPixelSize(pixel_size)
                font.setBold(bool(bold))
                if QFontMetricsF(font).horizontalAdvance(text) <= max_width - 3.0:
                    return font
                pixel_size -= 1
            font = QFont(family)
            font.setPixelSize(max(9, pixel_size))
            font.setBold(bool(bold))
            return font

        def add_text(text: object, x: float = 0.0,
                     cell_width: float | None = None,
                     size_pt: float = 7.0, family: str = "Courier New",
                     bold: bool = False,
                     align=Qt.AlignmentFlag.AlignLeft,
                     row_height: float | None = None,
                     after: float = 0.0):
            nonlocal y
            value = str(text if text is not None else "")
            cell_width = width - x if cell_width is None else cell_width
            font = font_for(value, family, size_pt, bold, cell_width)
            metrics = QFontMetricsF(font)
            height = row_height or max(19.0, metrics.height() + 3.0)
            operations.append((
                "text", value, x, y, cell_width, height, font,
                align | Qt.AlignmentFlag.AlignVCenter,
            ))
            y += height + after

        def add_row(cells: list[tuple], row_height: float | None = None,
                    after: float = 0.0):
            nonlocal y
            prepared = []
            required_height = row_height or 0.0
            for text_value, x, cell_width, size_pt, family, bold, align in cells:
                value = str(text_value if text_value is not None else "")
                font = font_for(value, family, size_pt, bold, cell_width)
                required_height = max(
                    required_height,
                    QFontMetricsF(font).height() + 3.0,
                )
                prepared.append((value, x, cell_width, font, align))
            for value, x, cell_width, font, align in prepared:
                operations.append((
                    "text", value, x, y, cell_width, required_height, font,
                    align | Qt.AlignmentFlag.AlignVCenter,
                ))
            y += required_height + after

        def add_rule(before: float = 4.0, after: float = 4.0):
            nonlocal y
            y += before
            operations.append(("rule", 0.0, y, width))
            y += after

        def wrap_name(name: str, font: QFont, max_width: float) -> list[str]:
            metrics = QFontMetricsF(font)
            words = name.split() or [""]
            lines: list[str] = []
            current = ""
            for word in words:
                # Break an unusually long single token only when necessary.
                pieces: list[str] = []
                piece = ""
                for char in word:
                    if piece and metrics.horizontalAdvance(piece + char) > max_width:
                        pieces.append(piece)
                        piece = char
                    else:
                        piece += char
                if piece:
                    pieces.append(piece)
                for part in pieces:
                    candidate = f"{current} {part}".strip()
                    if current and metrics.horizontalAdvance(candidate) > max_width:
                        lines.append(current)
                        current = part
                    else:
                        current = candidate
            if current or not lines:
                lines.append(current)
            return lines

        def money(paise: object) -> str:
            try:
                return f"{int(paise or 0) / 100:.2f}"
            except (TypeError, ValueError):
                return "0.00"

        # 1. GST and mobile number share one line.
        gstin = RECEIPT_GSTIN.strip()
        phone = RECEIPT_PHONE.strip()
        address = RECEIPT_ADDRESS.strip()
        fssai = RECEIPT_FSSAI_NUMBER.strip()
        half = width / 2.0
        add_row([
            (f"GST: {gstin}" if gstin else "", 0.0, half, 6.2,
             "Courier New", False, Qt.AlignmentFlag.AlignLeft),
            (f"Cell: {phone}" if phone else "", half, half, 6.2,
             "Courier New", False, Qt.AlignmentFlag.AlignRight),
        ], row_height=22.0, after=2.0)

        # 2-4. Store identity; no enclosing box (matching supplied receipt).
        store_name = (
    RECEIPT_STORE_NAME.strip().upper()
    or str(receipt.get("store_name") or "RETAILSENSE STORE").upper()
)
        add_text(store_name, size_pt=15.0, family="Arial", bold=True,
                 align=Qt.AlignmentFlag.AlignHCenter, row_height=43.0, after=0.0)
        if address:
            add_text(address, size_pt=8.5, family="Arial",
                     align=Qt.AlignmentFlag.AlignHCenter, row_height=25.0, after=0.0)
        if fssai:
            add_text(f"FSSAI No: {fssai}", size_pt=8.0, family="Arial",
                     align=Qt.AlignmentFlag.AlignHCenter, row_height=23.0, after=3.0)

        # Date/time from the saved bill snapshot.
        try:
            parsed = datetime.strptime(
                str(receipt.get("bill_datetime", "")),
                "%d-%m-%Y %I:%M:%S %p",
            )
            receipt_date = parsed.strftime("%d.%m.%y")
            receipt_time = parsed.strftime("%I:%M %p")
        except (TypeError, ValueError):
            raw = str(receipt.get("bill_datetime") or "")
            receipt_date = raw[:10]
            receipt_time = ""

        # 5-8. Estimate / customer / bill identifier.
        add_rule(before=5.0, after=4.0)
        add_text("Estimate", size_pt=13.0, family="Arial", bold=True,
                 align=Qt.AlignmentFlag.AlignHCenter, row_height=35.0, after=1.0)
        add_rule(before=2.0, after=3.0)
        add_text("Name: Cash Sales", size_pt=9.0, family="Arial",
                 row_height=27.0, after=2.0)
        add_rule(before=1.0, after=2.0)

        bill_id = str(receipt.get("bill_id") or "")
        add_row([
            (f"No. : {bill_id}", 0.0, width * 0.68, 6.0,
             "Courier New", False, Qt.AlignmentFlag.AlignLeft),
            (f"Date : {receipt_date}", width * 0.68, width * 0.32, 6.0,
             "Courier New", False, Qt.AlignmentFlag.AlignRight),
        ], row_height=22.0, after=2.0)
        add_rule(before=1.0, after=2.0)

        # 9-13. Five fixed columns. Widths sum to exactly 576 dots / 72 mm.
        # A 30 mm item column leaves sufficient room for all four numeric cells.
        col_widths = [240.0, 82.0, 58.0, 98.0, 98.0]
        col_x = [0.0]
        for col_width in col_widths[:-1]:
            col_x.append(col_x[-1] + col_width)
        numeric_align = Qt.AlignmentFlag.AlignRight
        add_row([
            ("Item", col_x[0], col_widths[0], 7.2, "Courier New", True,
             Qt.AlignmentFlag.AlignLeft),
            ("MRP", col_x[1], col_widths[1], 7.0, "Courier New", True,
             numeric_align),
            ("Qty", col_x[2], col_widths[2], 7.0, "Courier New", True,
             numeric_align),
            ("Rate", col_x[3], col_widths[3], 7.0, "Courier New", True,
             numeric_align),
            ("Total", col_x[4], col_widths[4], 7.0, "Courier New", True,
             numeric_align),
        ], row_height=25.0, after=1.0)
        add_rule(before=1.0, after=2.0)

        total_mrp_paise = 0
        item_count = 0
        item_font = font_for("0123456789", "Courier New", 7.0, False, col_widths[0] - 5.0)
        item_metrics = QFontMetricsF(item_font)
        line_height = max(20.0, item_metrics.height() + 2.0)

        for line in receipt.get("lines", []):
            item_count += 1
            try:
                quantity = Decimal(str(line.get("quantity", 0) or 0))
            except (InvalidOperation, TypeError, ValueError):
                quantity = Decimal("0")

            mrp_value = line.get("mrp_paise")
            if mrp_value is None:
                mrp_value = line.get("purchase_price_paise")
            if mrp_value is None:
                mrp_value = line.get("unit_price_paise", 0)
            try:
                mrp_paise = int(mrp_value or 0)
            except (TypeError, ValueError):
                mrp_paise = 0

            total_mrp_paise += int(
                (quantity * Decimal(mrp_paise)).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                )
            )

            name = str(line.get("name") or "")
            name_lines = wrap_name(name, item_font, col_widths[0] - 6.0)
            row_height = max(22.0, len(name_lines) * line_height + 2.0)
            cell_values = [
                (money(mrp_paise), col_x[1], col_widths[1], 7.0),
                (f"{quantity:.2f}", col_x[2], col_widths[2], 6.8),
                (money(line.get("unit_price_paise", 0)), col_x[3], col_widths[3], 7.0),
                (money(line.get("line_total_paise", 0)), col_x[4], col_widths[4], 7.0),
            ]

            for index, part in enumerate(name_lines):
                font = font_for(part, "Courier New", 7.0, False, col_widths[0] - 6.0)
                operations.append((
                    "text", part, col_x[0] + 2.0,
                    y + index * line_height, col_widths[0] - 5.0,
                    line_height, font,
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                ))

            for value, x, cell_width, size_pt in cell_values:
                font = font_for(value, "Courier New", size_pt, False, cell_width - 3.0)
                operations.append((
                    "text", value, x, y, cell_width - 2.0, row_height, font,
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                ))
            y += row_height + 1.0

        add_rule(before=2.0, after=2.0)

        total_paise = int(receipt.get("total_paise", 0) or 0)
        subtotal_paise = int(receipt.get("subtotal_paise", 0) or 0)
        discount_paise = int(receipt.get("discount_paise", 0) or 0)
        savings_paise = max(0, total_mrp_paise - total_paise)

        add_row([
            (f"Total {item_count}", 0.0, width * 0.48, 7.0,
             "Courier New", False, Qt.AlignmentFlag.AlignLeft),
            (f"Total {money(total_paise)}", width * 0.48, width * 0.52, 7.0,
             "Courier New", False, Qt.AlignmentFlag.AlignRight),
        ], row_height=23.0, after=1.0)
        add_text(f"Time : {receipt_time}", size_pt=7.0, row_height=22.0, after=0.0)
        add_text("SUP", size_pt=7.0, row_height=22.0, after=1.0)
        add_rule(before=1.0, after=3.0)

        # 19. Net Total and amount share one row with independent alignment.
        add_row([
            ("Net Total", 0.0, width * 0.58, 14.0, "Courier New", True,
             Qt.AlignmentFlag.AlignLeft),
            (money(total_paise), width * 0.58, width * 0.42, 14.0, "Courier New", True,
             Qt.AlignmentFlag.AlignRight),
        ], row_height=42.0, after=2.0)
        add_rule(before=1.0, after=2.0)

        # 21-26. Savings, loyalty points, thank-you footer.
        add_row([
            ("இன்றைய சேமிப்பு", 0.0, width * 0.70, 8.5, "Nirmala UI", False,
             Qt.AlignmentFlag.AlignLeft),
            (money(savings_paise), width * 0.70, width * 0.30, 8.0, "Courier New", False,
             Qt.AlignmentFlag.AlignRight),
        ], row_height=27.0, after=1.0)
        add_rule(before=1.0, after=2.0)
        add_row([
            ("Point", 0.0, width * 0.50, 7.0, "Courier New", False,
             Qt.AlignmentFlag.AlignLeft),
            ("Total Point", width * 0.50, width * 0.50, 7.0, "Courier New", False,
             Qt.AlignmentFlag.AlignRight),
        ], row_height=22.0, after=1.0)
        add_rule(before=1.0, after=4.0)
        add_text("Thank You", size_pt=11.0, family="Arial", bold=True,
                 align=Qt.AlignmentFlag.AlignHCenter, row_height=30.0, after=1.0)
        add_text("......Welcome......", size_pt=10.5, family="Arial", bold=True,
                 align=Qt.AlignmentFlag.AlignHCenter, row_height=29.0, after=3.0)

        return operations, y

    def _download_receipt(self, receipt: dict) -> bool:
        """Export one dynamically sized 80 mm / 203-DPI thermal-style PDF.

        This uses Qt's QPrinter in PdfFormat (download/export), not a Windows
        physical-printer driver. The logical canvas is measured in 203-DPI dots:
        80 mm = 640 dots, with 576 printable dots and 32-dot side margins.
        """
        default_name = f"RetailSense_{receipt['bill_id']}.pdf"
        downloads_dir = Path(
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DownloadLocation
            ) or str(Path.home() / "Downloads")
        )
        try:
            downloads_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            downloads_dir = Path.home()

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Download Bill as PDF",
            str(downloads_dir / default_name),
            "PDF Files (*.pdf)",
        )
        if not file_path:
            return False
        if not file_path.lower().endswith(".pdf"):
            file_path += ".pdf"

        painter = None
        try:
            dpi = 203
            dots_per_mm = dpi / 25.4
            page_width_dots = int(round(80.0 * dots_per_mm))  # 640 dots
            margin_dots = int(round(4.0 * dots_per_mm))       # 32 dots
            content_width_dots = 576.0                        # exactly 72 mm

            operations, content_height_dots = self._build_receipt_drawing_ops(
                receipt, content_width_dots
            )
            # Keep the receipt on a single dynamic page. The bottom allowance
            # is feed/cut space, not scaling or an artificial fixed page size.
            bottom_feed_dots = int(round(3.0 * dots_per_mm))
            page_height_dots = int(round(
                margin_dots + content_height_dots + margin_dots + bottom_feed_dots
            ))
            page_height_mm = page_height_dots / dots_per_mm

            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(file_path)
            printer.setDocName(default_name)
            printer.setResolution(dpi)

            page_size = QPageSize(
                QSizeF(80.0, page_height_mm),
                QPageSize.Unit.Millimeter,
                "RetailSense 80mm Dynamic Receipt",
                QPageSize.SizeMatchPolicy.ExactMatch,
            )
            page_layout = QPageLayout(
                page_size,
                QPageLayout.Orientation.Portrait,
                QMarginsF(0.0, 0.0, 0.0, 0.0),
                QPageLayout.Unit.Millimeter,
            )
            printer.setPageLayout(page_layout)
            printer.setFullPage(True)

            painter = QPainter()
            if not painter.begin(printer):
                raise RuntimeError("Could not start the PDF drawing device.")

            # QPrinter's active device size is used to keep drawing coordinates
            # in physical 203-DPI dots and avoid implicit scaling/cropping.
            device_width = int(printer.width())
            device_height = int(printer.height())
            if device_width <= 0 or device_height <= 0:
                raise RuntimeError("The PDF page has invalid dimensions.")
            if abs(device_width - page_width_dots) > 2:
                raise RuntimeError(
                    f"Unexpected 80 mm page width: {device_width} dots; "
                    f"expected approximately {page_width_dots}."
                )
            if abs(device_height - page_height_dots) > 2:
                raise RuntimeError(
                    f"Unexpected dynamic page height: {device_height} dots; "
                    f"expected approximately {page_height_dots}."
                )

            painter.setWindow(QRect(0, 0, device_width, device_height))
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.GlobalColor.black)

            for operation in operations:
                kind = operation[0]
                if kind == "text":
                    (_, text_value, x, y_pos, cell_width, cell_height,
                     font, align) = operation
                    painter.setFont(font)
                    painter.setPen(Qt.GlobalColor.black)
                    painter.drawText(
                        QRectF(
                            margin_dots + x,
                            margin_dots + y_pos,
                            cell_width,
                            cell_height,
                        ),
                        int(align),
                        text_value,
                    )
                elif kind == "rule":
                    _, x1, y_pos, x2 = operation
                    painter.save()
                    painter.setPen(QPen(
                        Qt.GlobalColor.black,
                        1.25,
                        Qt.PenStyle.DashLine,
                    ))
                    painter.drawLine(
                        QPointF(margin_dots + x1, margin_dots + y_pos),
                        QPointF(margin_dots + x2, margin_dots + y_pos),
                    )
                    painter.restore()

            if not painter.end():
                raise RuntimeError("The PDF drawing device could not be finalized.")
            painter = None

            pdf_path = Path(file_path)
            if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
                raise RuntimeError("The PDF file was not created successfully.")

            QMessageBox.information(
                self,
                "Bill Downloaded",
                f"80 mm receipt saved as a single-page PDF:\n{file_path}",
            )
            return True

        except Exception as exc:
            if painter is not None and painter.isActive():
                painter.end()
            try:
                Path(file_path).unlink(missing_ok=True)
            except OSError:
                pass
            QMessageBox.critical(
                self,
                "PDF Download Failed",
                f"The receipt could not be saved as a PDF.\n\n{exc}",
            )
            return False

    def _handle_download_bill(self):
        # A selected history row takes precedence. Historical downloads only
        # read saved sale snapshots; they never create another sale or deduct stock.
        if self._selected_history_sale_id:
            try:
                receipt = self._load_historical_receipt(
                    self._selected_history_sale_id
                )
            except Exception as exc:
                QMessageBox.critical(
                    self,
                    "Historical Bill Error",
                    f"Could not load the selected bill.\n\n{exc}",
                )
                return

            if receipt is None:
                QMessageBox.warning(
                    self,
                    "Bill Not Found",
                    "The selected bill could not be found in this store.",
                )
                self._load_bill_history()
                return

            # Do not reset or modify the in-progress current bill.
            self._download_receipt(receipt)
            return

        # A paid sale is already committed. A repeat click only retries the PDF download;
        # it must never deduct stock or insert the same sale twice.
        if self.bill_processed and self.last_completed_receipt:
            if self._download_receipt(self.last_completed_receipt):
                self._reset_after_paid_download()
            return

        try:
            bill = self._collect_bill_lines()
        except Exception as exc:
            QMessageBox.warning(self, "Bill Validation", str(exc))
            return

        dialog = PaymentConfirmationDialog(bill["total_paise"], self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        payment_method, paid = dialog.selection()
        sale_id = None
        occurred_at = None
        store_name = "RetailSense Store"

        if paid:
            try:
                sale_id, occurred_at, store_name = self._record_paid_sale(
                    bill,
                    payment_method,
                )
            except Exception as exc:
                QMessageBox.critical(
                    self,
                    "Payment / Sale Failed",
                    f"The sale was not completed. No stock was deducted.\n\n{exc}",
                )
                return

        else:
            # Not-paid cash receipts are estimates only. They do not create a
            # completed sale and do not reduce stock until payment is received.
            connection = get_connection()
            try:
                store = connection.execute(
                    "SELECT name FROM stores WHERE store_id = ? AND tenant_id = ?",
                    (self.store_id, self.tenant_id),
                ).fetchone()
                if store:
                    store_name = store["name"]
            finally:
                connection.close()

        receipt = self._make_receipt_data(
            bill,
            payment_method,
            paid,
            store_name,
            sale_id=sale_id,
            occurred_at=occurred_at,
        )

        if paid:
            self.bill_processed = True
            self.last_completed_receipt = receipt

        if self._download_receipt(receipt):
            if paid:
                self._load_bill_history()
                self._reset_after_paid_download()
            else:
                self._show_status(
                    "Unpaid estimate PDF downloaded. Stock was not deducted; "
                    "select Download Bill again when payment is received."
                )
        elif paid:
            self.print_button.setText("Download Receipt")
            self._show_status(
                "Payment recorded and stock deducted, but PDF download failed. "
                "Use Download Receipt to save the PDF again."
            )

    def _reset_after_paid_download(self):
        self.row_products.clear()
        self.last_valid_values.clear()
        self.bill_processed = False
        self.last_completed_receipt = None
        self._create_new_bill_identity()
        self.bill_id_label.setText(self.bill_id)
        self.datetime_label.setText(self.bill_datetime)
        self.cash_radio.setChecked(True)
        self._initialize_rows()
        self._refresh_totals()
        self.print_button.setText("Download Bill")
        self._show_status("Paid bill PDF downloaded successfully. Ready for the next customer.")

    # =====================================================
    # BILL HISTORY
    # =====================================================

    def _clear_history_selection(self):
        """Return the download action to the active, unsaved bill."""
        self._selected_history_sale_id = None
        if hasattr(self, "print_button"):
            self.print_button.setText("Download Bill")
        if hasattr(self, "history_table"):
            self.history_table.clearSelection()

    def _on_history_cell_clicked(self, row: int, column: int):
        """Select a saved bill so Download Bill exports that historical receipt."""
        first_cell = self.history_table.item(row, 0)
        sale_id = (
            first_cell.data(Qt.ItemDataRole.UserRole)
            if first_cell is not None
            else None
        )
        if not sale_id:
            self._clear_history_selection()
            self._show_status("This history row has no saved sale record.")
            return

        self._selected_history_sale_id = str(sale_id)
        invoice_number = first_cell.text()
        self.print_button.setText("Download Selected Bill")
        self._show_status(
            f"Previous bill selected: {invoice_number}. "
            "Click Download Selected Bill to export its receipt. "
            "Your current bill remains unchanged."
        )

    def _load_historical_receipt(self, sale_id: str) -> dict | None:
        """Rebuild a receipt from immutable sale/item snapshots in SQLite."""
        connection = get_connection()
        try:
            sale = connection.execute(
                """
                SELECT s.sale_id, s.tenant_id, s.store_id, s.invoice_number,
                       s.subtotal_paise, s.discount_paise, s.total_paise,
                       s.status, s.occurred_at, st.name AS store_name
                FROM sales AS s
                JOIN stores AS st ON st.store_id = s.store_id
                WHERE s.sale_id = ? AND s.store_id = ? AND s.tenant_id = ?
                """,
                (sale_id, self.store_id, self.tenant_id),
            ).fetchone()
            if sale is None:
                return None

            item_rows = connection.execute(
                """
                SELECT si.product_name_snapshot, si.barcode_snapshot, si.quantity,
                       si.unit_price_paise, si.discount_paise, si.line_total_paise,
                       COALESCE(p.purchase_price_paise, si.unit_price_paise) AS mrp_paise
                FROM sale_items AS si
                LEFT JOIN products AS p ON p.product_id = si.product_id
                WHERE si.sale_id = ?
                ORDER BY si.rowid
                """,
                (sale_id,),
            ).fetchall()

            payment_rows = connection.execute(
                """
                SELECT method, amount_paise
                FROM payments
                WHERE sale_id = ?
                ORDER BY created_at, payment_id
                """,
                (sale_id,),
            ).fetchall()
        finally:
            connection.close()

        if not item_rows:
            raise ValueError("The saved bill has no item snapshots.")

        lines = []
        for item in item_rows:
            quantity = Decimal(str(item["quantity"]))
            unit_price = int(item["unit_price_paise"])
            discount = int(item["discount_paise"] or 0)
            line_total = int(item["line_total_paise"])
            lines.append({
                "product_id": "",
                "name": str(item["product_name_snapshot"]),
                "barcode": item["barcode_snapshot"],
                "quantity": quantity,
                "mrp_paise": int(item["mrp_paise"] or unit_price),
                "unit_price_paise": unit_price,
                "gross_paise": line_total + discount,
                "discount_paise": discount,
                "line_total_paise": line_total,
            })

        payment_methods = []
        paid_amount = 0
        for payment in payment_rows:
            method = str(payment["method"]).upper()
            if method not in payment_methods:
                payment_methods.append(method)
            paid_amount += int(payment["amount_paise"] or 0)

        status_value = str(sale["status"]).lower()
        is_paid = (
            status_value == "completed"
            and bool(payment_rows)
            and paid_amount >= int(sale["total_paise"])
        )
        if payment_methods:
            payment_method = " / ".join(payment_methods)
        else:
            payment_method = "NOT RECORDED"

        occurred_at = str(sale["occurred_at"] or "")
        try:
            parsed_datetime = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
            bill_datetime = parsed_datetime.astimezone().strftime(
                "%d-%m-%Y %I:%M:%S %p"
            )
        except (ValueError, TypeError):
            bill_datetime = occurred_at or "Date unavailable"

        if status_value == "cancelled":
            receipt_title = "CANCELLED BILL"
            payment_status = "CANCELLED"
        elif status_value == "returned":
            receipt_title = "RETURNED BILL"
            payment_status = "RETURNED"
        elif is_paid:
            receipt_title = "CASH SALES"
            payment_status = "PAID"
        else:
            receipt_title = "ESTIMATE / PAYMENT PENDING"
            payment_status = "NOT PAID"

        return {
            "store_name": str(sale["store_name"] or "RetailSense Store"),
            "bill_id": str(sale["invoice_number"]),
            "bill_datetime": bill_datetime,
            "printed_datetime": datetime.now().astimezone().strftime(
                "%d-%m-%Y %I:%M:%S %p"
            ),
            "payment_method": payment_method,
            "payment_status": payment_status,
            "receipt_title": receipt_title,
            "lines": lines,
            "subtotal_paise": int(sale["subtotal_paise"]),
            "discount_paise": int(sale["discount_paise"]),
            "total_paise": int(sale["total_paise"]),
            "total_quantity": sum(
                (line["quantity"] for line in lines), Decimal("0")
            ),
            "sale_id": str(sale["sale_id"]),
            "occurred_at": occurred_at,
        }

    def _load_bill_history(self):

        connection = get_connection()

        try:
            rows = connection.execute(
                """
                SELECT
                    s.sale_id,
                    s.invoice_number,
                    s.occurred_at,
                    s.total_paise,
                    s.status,
                    COALESCE(
                        GROUP_CONCAT(DISTINCT p.method),
                        '-'
                    ) AS payment_method
                FROM sales AS s
                LEFT JOIN payments AS p
                    ON p.sale_id = s.sale_id
                WHERE s.store_id = ? AND s.tenant_id = ?
                GROUP BY s.sale_id
                ORDER BY s.occurred_at DESC
                LIMIT 50
                """,
                (self.store_id, self.tenant_id),
            ).fetchall()

            records = [dict(row) for row in rows]

        except Exception as exc:
            records = []
            print(f"Billing history error: {exc}")

        finally:
            connection.close()

        self.history_table.setRowCount(len(records))

        for row, sale in enumerate(records):
            values = (
                sale.get("invoice_number", ""),
                sale.get("occurred_at", ""),
                sale.get("payment_method", "-"),
                f"₹ {sale.get('total_paise', 0) / 100:,.2f}",
                sale.get("status", ""),
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setData(
                    Qt.ItemDataRole.UserRole,
                    sale.get("sale_id"),
                )
                item.setToolTip(
                    "Click this row, then click Download Selected Bill "
                    "to download the saved receipt."
                )
                self.history_table.setItem(row, column, item)

        # Preserve selection only if the sale is still present in history.
        if self._selected_history_sale_id:
            selected_row = None
            for row in range(self.history_table.rowCount()):
                item = self.history_table.item(row, 0)
                if item and str(item.data(Qt.ItemDataRole.UserRole)) == self._selected_history_sale_id:
                    selected_row = row
                    break
            if selected_row is None:
                self._clear_history_selection()
            else:
                self.history_table.selectRow(selected_row)

    # =====================================================
    # STATUS
    # =====================================================

    def _show_status(self, message):

        self.status_label.setText(message)
