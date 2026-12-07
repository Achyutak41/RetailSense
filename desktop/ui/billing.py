
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from PySide6.QtCore import (
    Qt,
    QTimer,
    Signal,
    QStringListModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractItemDelegate,
    QCompleter,
    QStyledItemDelegate,
    QButtonGroup,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from local_storage.database import get_connection
from desktop.services.product_service import (
    find_product_by_barcode,
    search_products,
)


INITIAL_ROWS = 12
MORE_BLANK_ROWS = 12


# =========================================================
# PRODUCT AUTOCOMPLETE DELEGATE
# =========================================================

class ProductAutocompleteDelegate(QStyledItemDelegate):
    """
    Provides live product autocomplete inside editable table cells.

    Column 1: Item Code / Barcode
    Column 2: Item Name

    Suggestions are retrieved from the existing SQLite catalogue.
    """

    product_selected = Signal(int, object)
    status_message = Signal(str)

    def __init__(self, store_id: str, parent=None):
        super().__init__(parent)

        self.store_id = store_id
        self.editors = {}

    def createEditor(self, parent, option, index):

        editor = QLineEdit(parent)
        editor.setClearButtonEnabled(True)

        row = index.row()
        column = index.column()

        model = QStringListModel(editor)

        completer = QCompleter(model, editor)

        completer.setCaseSensitivity(
            Qt.CaseSensitivity.CaseInsensitive
        )

        completer.setFilterMode(
            Qt.MatchFlag.MatchContains
        )

        completer.setCompletionMode(
            QCompleter.CompletionMode.PopupCompletion
        )

        completer.setMaxVisibleItems(10)

        editor.setCompleter(completer)

        timer = QTimer(editor)
        timer.setSingleShot(True)
        timer.setInterval(180)

        context = {
            "row": row,
            "column": column,
            "model": model,
            "completer": completer,
            "timer": timer,
            "products": {},
        }

        editor_key = id(editor)
        self.editors[editor_key] = context

        timer.timeout.connect(
            lambda e=editor: self._run_lookup(e)
        )

        editor.textEdited.connect(
            lambda text, e=editor:
                self._schedule_lookup(e, text)
        )

        completer.activated.connect(
            lambda text, e=editor:
                self._apply_completion(e, text)
        )

        # Barcode scanner normally sends Enter after scanning.
        if column == 1:

            editor.returnPressed.connect(
                lambda e=editor:
                    self._lookup_exact_barcode(e)
            )

        editor.destroyed.connect(
            lambda *args, key=editor_key:
                self.editors.pop(key, None)
        )

        return editor

    def setEditorData(self, editor, index):

        value = index.data(Qt.ItemDataRole.EditRole)

        editor.setText(str(value or ""))
        editor.selectAll()

    def setModelData(self, editor, model, index):

        model.setData(
            index,
            editor.text().strip(),
            Qt.ItemDataRole.EditRole,
        )

    def updateEditorGeometry(self, editor, option, index):

        editor.setGeometry(option.rect)

    def _get_context(self, editor):

        return self.editors.get(id(editor))

    def _schedule_lookup(self, editor, text):

        context = self._get_context(editor)

        if context is None:
            return

        context["timer"].stop()

        column = context["column"]

        minimum_length = 1 if column == 1 else 2

        if len(text.strip()) < minimum_length:
            context["completer"].popup().hide()
            return

        context["timer"].start()

    def _run_lookup(self, editor):

        context = self._get_context(editor)

        if context is None:
            return

        query = editor.text().strip()

        if not query:
            return

        try:

            products = search_products(
                store_id=self.store_id,
                search_text=query,
                limit=20,
            )

        except Exception as exc:

            self.status_message.emit(
                f"Product search failed: {exc}"
            )

            return

        suggestions = {}

        for product in products:

            code = (
                product.get("barcode")
                or product.get("sku")
                or "No code"
            )

            price = (
                Decimal(product["selling_price_paise"])
                / Decimal("100")
            )

            if context["column"] == 1:

                label = (
                    f"{code} | {product['name']} | "
                    f"₹ {price:,.2f}"
                )

            else:

                label = (
                    f"{product['name']} | {code} | "
                    f"₹ {price:,.2f}"
                )

            suggestions[label] = product

        context["products"] = suggestions

        context["model"].setStringList(
            list(suggestions.keys())
        )

        completer = context["completer"]

        if suggestions:

            completer.setCompletionPrefix(query)
            completer.complete()

        else:

            completer.popup().hide()

    def _finish_editor(self, editor):

        self.commitData.emit(editor)

        self.closeEditor.emit(
            editor,
            QAbstractItemDelegate.EndEditHint.NoHint,
        )

    def _apply_completion(self, editor, selected_text):

        context = self._get_context(editor)

        if context is None:
            return

        product = context["products"].get(selected_text)

        if product is None:
            return

        if context["column"] == 1:

            display_value = (
                product.get("barcode")
                or product.get("sku")
                or ""
            )

        else:

            display_value = product["name"]

        editor.setText(display_value)

        row = context["row"]

        self._finish_editor(editor)

        self.product_selected.emit(
            row,
            product,
        )

    def _lookup_exact_barcode(self, editor):

        context = self._get_context(editor)

        if context is None:
            return

        barcode = editor.text().strip()

        if not barcode:
            return

        try:

            product = find_product_by_barcode(
                store_id=self.store_id,
                barcode=barcode,
            )

        except Exception as exc:

            self.status_message.emit(
                f"Barcode lookup failed: {exc}"
            )

            return

        if product is None:

            # Search again to show possible matching codes/SKUs.
            self._run_lookup(editor)

            self.status_message.emit(
                f"Barcode '{barcode}' was not found. "
                "Choose a matching suggestion if available."
            )

            return

        row = context["row"]

        editor.setText(barcode)

        self._finish_editor(editor)

        self.product_selected.emit(
            row,
            product,
        )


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

        # Maps table row number to its selected catalogue product.
        self.row_products = {}

        # Last valid quantity and discount for validation rollback.
        self.last_valid_values = {}

        self._updating_table = False

        self._create_new_bill_identity()

        self._build_ui()

        self._load_bill_history()

        self._ensure_input_rows()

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

        # Bill identity and payment method.

        header = QHBoxLayout()

        identity_group = QGroupBox("Current Bill")
        identity_layout = QGridLayout(identity_group)

        identity_layout.addWidget(
            QLabel("Bill ID"),
            0,
            0,
        )

        self.bill_id_label = QLabel(self.bill_id)

        self.bill_id_label.setStyleSheet(
            "font-weight: bold;"
        )

        identity_layout.addWidget(
            self.bill_id_label,
            0,
            1,
        )

        identity_layout.addWidget(
            QLabel("Date & Time"),
            1,
            0,
        )

        self.datetime_label = QLabel(
            self.bill_datetime
        )

        identity_layout.addWidget(
            self.datetime_label,
            1,
            1,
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

        # Main full-width editable table.

        table_heading = QLabel(
            "Current Bill Items — Editable Product Rows"
        )

        table_heading.setStyleSheet(
            "font-size: 17px; font-weight: bold;"
        )

        root.addWidget(table_heading)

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

        self.bill_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectItems
        )

        self.bill_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )

        self.bill_table.setEditTriggers(
            QAbstractItemView.EditTrigger.SelectedClicked
            | QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )

        self.bill_table.setAlternatingRowColors(True)

        self.bill_table.setSortingEnabled(False)

        self.bill_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )

        self.bill_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        self.product_delegate = ProductAutocompleteDelegate(
            self.store_id,
            self.bill_table,
        )

        self.bill_table.setItemDelegateForColumn(
            1,
            self.product_delegate,
        )

        self.bill_table.setItemDelegateForColumn(
            2,
            self.product_delegate,
        )

        self.product_delegate.product_selected.connect(
            self._assign_product_to_row
        )

        self.product_delegate.status_message.connect(
            self._show_status
        )

        self.bill_table.itemChanged.connect(
            self._on_bill_item_changed
        )

        root.addWidget(self.bill_table, 5)

        self.status_label = QLabel(
            "Click any Item Code or Item Name cell and start typing. "
            "Product suggestions will appear automatically."
        )

        self.status_label.setWordWrap(True)

        root.addWidget(self.status_label)

        # Previous billing history.

        history_heading = QLabel(
            "Previous Billing History"
        )

        history_heading.setStyleSheet(
            "font-size: 17px; font-weight: bold;"
        )

        root.addWidget(history_heading)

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

        self.history_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.history_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        root.addWidget(self.history_table, 2)

        # Action buttons.

        actions = QHBoxLayout()

        self.remove_line_button = QPushButton(
            "Remove Selected Item"
        )

        self.clear_bill_button = QPushButton(
            "Clear Current Bill"
        )

        actions.addWidget(self.remove_line_button)
        actions.addWidget(self.clear_bill_button)
        actions.addStretch(1)

        root.addLayout(actions)

        # Totals.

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

        self.new_bill_button = QPushButton(
            "New Bill"
        )

        footer.addWidget(self.subtotal_label)
        footer.addWidget(self.discount_label)
        footer.addStretch(1)
        footer.addWidget(self.grand_total_label)
        footer.addWidget(self.new_bill_button)

        root.addLayout(footer)

        # Signals.

        self.remove_line_button.clicked.connect(
            self._remove_selected_line
        )

        self.clear_bill_button.clicked.connect(
            self._clear_current_bill
        )

        self.new_bill_button.clicked.connect(
            self._start_new_bill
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

            QTableWidget {
                background-color: #252525;
                alternate-background-color: #303030;
                gridline-color: #444444;
                selection-background-color: #2563eb;
            }

            QHeaderView::section {
                background-color: #353535;
                padding: 8px;
                border: none;
                font-weight: bold;
            }

            QLineEdit {
                background-color: #303030;
                color: white;
                border: 1px solid #555555;
                padding: 4px;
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

            QListView {
                background-color: #303030;
                color: white;
                selection-background-color: #2563eb;
            }
        """)

    # =====================================================
    # CREATE EDITABLE TABLE ROWS
    # =====================================================

    def _create_item(
        self,
        text: str = "",
        editable: bool = False,
    ):

        item = QTableWidgetItem(text)

        flags = (
            Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsEnabled
        )

        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable

        item.setFlags(flags)

        return item

    def _append_blank_row(self):

        row = self.bill_table.rowCount()

        self._updating_table = True

        try:

            self.bill_table.insertRow(row)

            self.bill_table.setItem(
                row,
                0,
                self._create_item(str(row + 1)),
            )

            self.bill_table.setItem(
                row,
                1,
                self._create_item("", editable=True),
            )

            self.bill_table.setItem(
                row,
                2,
                self._create_item("", editable=True),
            )

            self.bill_table.setItem(
                row,
                3,
                self._create_item("—"),
            )

            self.bill_table.setItem(
                row,
                4,
                self._create_item("", editable=True),
            )

            self.bill_table.setItem(
                row,
                5,
                self._create_item("", editable=True),
            )

            self.bill_table.setItem(
                row,
                6,
                self._create_item("—"),
            )

            self.bill_table.setRowHeight(row, 34)

        finally:
            self._updating_table = False

    def _row_is_blank(self, row: int) -> bool:

        if row in self.row_products:
            return False

        code_item = self.bill_table.item(row, 1)
        name_item = self.bill_table.item(row, 2)

        code = code_item.text().strip() if code_item else ""
        name = name_item.text().strip() if name_item else ""

        return not code and not name

    def _ensure_input_rows(self):

        blank_count = sum(
            1
            for row in range(self.bill_table.rowCount())
            if self._row_is_blank(row)
        )

        while blank_count < MORE_BLANK_ROWS:

            self._append_blank_row()
            blank_count += 1

    def _set_cell_text(
        self,
        row: int,
        column: int,
        text: str,
    ):

        item = self.bill_table.item(row, column)

        if item is None:

            item = self._create_item(
                text,
                editable=column in (1, 2, 4, 5),
            )

            self.bill_table.setItem(
                row,
                column,
                item,
            )

        else:
            item.setText(text)

    # =====================================================
    # PRODUCT AUTOCOMPLETE SELECTION
    # =====================================================

    def _read_quantity(self, row: int) -> Decimal:

        item = self.bill_table.item(row, 4)

        if item is None or not item.text().strip():
            return Decimal("1")

        try:
            value = Decimal(item.text().strip())

            if value.is_finite() and value > 0:
                return value

        except InvalidOperation:
            pass

        return Decimal("1")

    def _read_discount(self, row: int) -> int:

        item = self.bill_table.item(row, 5)

        if item is None or not item.text().strip():
            return 0

        try:

            amount = Decimal(
                item.text().strip().replace(",", "")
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

    def _assign_product_to_row(
        self,
        row: int,
        product: dict,
    ):

        if row < 0 or row >= self.bill_table.rowCount():
            return

        try:

            product_id = product["product_id"]

            price_paise = int(
                product["selling_price_paise"]
            )

            available_stock = Decimal(
                str(product.get("quantity_on_hand", 0))
            )

            if not available_stock.is_finite():
                raise ValueError("Invalid available stock.")

        except (
            KeyError,
            TypeError,
            ValueError,
            InvalidOperation,
        ):

            QMessageBox.warning(
                self,
                "Invalid Product",
                "The selected product has invalid price or stock data.",
            )

            return

        quantity = self._read_quantity(row)
        discount = self._read_discount(row)

        existing_row = None

        for other_row, other_product in self.row_products.items():

            if (
                other_row != row
                and other_product["product_id"] == product_id
            ):

                existing_row = other_row
                break

        # Repeated product: increment its existing line.
        if existing_row is not None:

            existing_quantity = self._read_quantity(
                existing_row
            )

            combined_quantity = existing_quantity + quantity

            if combined_quantity > available_stock:

                QMessageBox.warning(
                    self,
                    "Insufficient Stock",
                    f"Product: {product['name']}\n"
                    f"Available stock: {available_stock}\n"
                    f"Requested combined quantity: {combined_quantity}",
                )

                return

            self._updating_table = True

            try:

                self._set_cell_text(
                    existing_row,
                    4,
                    format(combined_quantity, "f"),
                )

                existing_discount = self._read_discount(
                    existing_row
                )

                self._set_cell_text(
                    existing_row,
                    5,
                    f"{(existing_discount + discount) / 100:.2f}",
                )

                # Clear this entry row after merging.
                self._clear_row(row)

            finally:
                self._updating_table = False

            self._remember_valid_values(existing_row)
            self._refresh_row_total(existing_row)

            self._ensure_input_rows()
            self._refresh_totals()

            self._show_status(
                f"Repeated product found. Quantity updated in "
                f"the existing {product['name']} line."
            )

            return

        if quantity > available_stock:

            QMessageBox.warning(
                self,
                "Insufficient Stock",
                f"Product: {product['name']}\n"
                f"Available stock: {available_stock}\n"
                f"Requested quantity: {quantity}",
            )

            return

        gross = int(
            (
                quantity * Decimal(price_paise)
            ).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
        )

        if discount > gross:

            QMessageBox.warning(
                self,
                "Invalid Discount",
                "Discount cannot exceed the product line amount.",
            )

            return

        self._updating_table = True

        try:

            self.row_products[row] = product

            self._set_cell_text(
                row,
                0,
                str(row + 1),
            )

            self._set_cell_text(
                row,
                1,
                product.get("barcode") or product.get("sku") or "",
            )

            self._set_cell_text(
                row,
                2,
                product["name"],
            )

            self._set_cell_text(
                row,
                3,
                f"{price_paise / 100:.2f}",
            )

            self._set_cell_text(
                row,
                4,
                format(quantity, "f"),
            )

            self._set_cell_text(
                row,
                5,
                f"{discount / 100:.2f}",
            )

        finally:
            self._updating_table = False

        self._remember_valid_values(row)
        self._refresh_row_total(row)

        self._ensure_input_rows()
        self._refresh_totals()

        self._show_status(
            f"Selected {product['name']}. "
            "Product details filled automatically."
        )

    def _clear_row(self, row: int):

        self.row_products.pop(row, None)
        self.last_valid_values.pop(row, None)

        self._set_cell_text(row, 0, str(row + 1))
        self._set_cell_text(row, 1, "")
        self._set_cell_text(row, 2, "")
        self._set_cell_text(row, 3, "—")
        self._set_cell_text(row, 4, "")
        self._set_cell_text(row, 5, "")
        self._set_cell_text(row, 6, "—")

    # =====================================================
    # QUANTITY AND DISCOUNT EDITING
    # =====================================================

    def _remember_valid_values(self, row: int):

        if row not in self.row_products:
            return

        self.last_valid_values[row] = {
            "quantity": self._read_quantity(row),
            "discount": self._read_discount(row),
        }

    def _on_bill_item_changed(self, item):

        if self._updating_table:
            return

        row = item.row()
        column = item.column()

        if row >= self.bill_table.rowCount():
            return

        # If user changes an identified product's code or name,
        # remove its old product identity until a new match is selected.
        if column in (1, 2):

            if row in self.row_products:

                self.row_products.pop(row, None)
                self.last_valid_values.pop(row, None)

                self._updating_table = True

                try:
                    self._set_cell_text(row, 3, "—")
                    self._set_cell_text(row, 6, "—")
                finally:
                    self._updating_table = False

                self._refresh_totals()

            return

        if column not in (4, 5):
            return

        if row not in self.row_products:
            return

        product = self.row_products[row]

        previous = self.last_valid_values.get(
            row,
            {
                "quantity": Decimal("1"),
                "discount": 0,
            },
        )

        try:

            quantity_text = (
                self.bill_table.item(row, 4).text().strip()
            )

            discount_text = (
                self.bill_table.item(row, 5).text().strip()
            )

            quantity = (
                Decimal(quantity_text)
                if quantity_text
                else Decimal("1")
            )

            discount_amount = (
                Decimal(
                    discount_text.replace(",", "")
                )
                if discount_text
                else Decimal("0")
            )

            if (
                not quantity.is_finite()
                or quantity <= 0
                or not discount_amount.is_finite()
                or discount_amount < 0
            ):
                raise InvalidOperation

        except (InvalidOperation, ValueError):

            QMessageBox.warning(
                self,
                "Invalid Value",
                "Enter a valid quantity and non-negative discount.",
            )

            self._restore_row_values(row, previous)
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

            self._restore_row_values(row, previous)
            return

        price_paise = int(
            product["selling_price_paise"]
        )

        gross = int(
            (
                quantity * Decimal(price_paise)
            ).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
        )

        discount_paise = int(
            (discount_amount * 100).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
        )

        if discount_paise > gross:

            QMessageBox.warning(
                self,
                "Invalid Discount",
                "Discount cannot exceed the product line amount.",
            )

            self._restore_row_values(row, previous)
            return

        self.last_valid_values[row] = {
            "quantity": quantity,
            "discount": discount_paise,
        }

        self._refresh_row_total(row)
        self._refresh_totals()

    def _restore_row_values(self, row: int, values: dict):

        self._updating_table = True

        try:

            self._set_cell_text(
                row,
                4,
                format(values["quantity"], "f"),
            )

            self._set_cell_text(
                row,
                5,
                f"{values['discount'] / 100:.2f}",
            )

        finally:
            self._updating_table = False

        self._refresh_row_total(row)
        self._refresh_totals()

    # =====================================================
    # ROW TOTAL
    # =====================================================

    def _refresh_row_total(self, row: int):

        product = self.row_products.get(row)

        if product is None:
            self._set_cell_text(row, 6, "—")
            return

        quantity = self._read_quantity(row)
        discount = self._read_discount(row)

        price = Decimal(
            product["selling_price_paise"]
        )

        gross = int(
            (quantity * price).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
        )

        total = max(0, gross - discount)

        self._updating_table = True

        try:
            self._set_cell_text(
                row,
                6,
                f"{total / 100:,.2f}",
            )
        finally:
            self._updating_table = False

    # =====================================================
    # GRAND TOTAL
    # =====================================================

    def _refresh_totals(self):

        subtotal = 0
        discount = 0

        for row, product in self.row_products.items():

            if row >= self.bill_table.rowCount():
                continue

            quantity = self._read_quantity(row)
            line_discount = self._read_discount(row)

            price = int(
                product["selling_price_paise"]
            )

            gross = int(
                (
                    quantity * Decimal(price)
                ).quantize(
                    Decimal("1"),
                    rounding=ROUND_HALF_UP,
                )
            )

            subtotal += gross
            discount += line_discount

        grand_total = max(0, subtotal - discount)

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
    # REMOVE SELECTED PRODUCT
    # =====================================================

    def _remove_selected_line(self):

        row = self.bill_table.currentRow()

        if row not in self.row_products:

            QMessageBox.information(
                self,
                "Select Product",
                "Select a row containing a product first.",
            )

            return

        self._updating_table = True

        try:
            self._clear_row(row)
        finally:
            self._updating_table = False

        self._ensure_input_rows()
        self._refresh_totals()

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

        self._updating_table = True

        try:

            self.row_products.clear()
            self.last_valid_values.clear()

            self.bill_table.setRowCount(0)

            for _ in range(INITIAL_ROWS):
                self._append_blank_row()

        finally:
            self._updating_table = False

        self._refresh_totals()

        self._show_status(
            "Current bill cleared."
        )

    # =====================================================
    # NEW BILL
    # =====================================================

    def _start_new_bill(self):

        if self.row_products:

            answer = QMessageBox.question(
                self,
                "Start New Bill",
                "Current bill has products. "
                "Clear it and start a new bill?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if answer != QMessageBox.StandardButton.Yes:
                return

        self.row_products.clear()
        self.last_valid_values.clear()

        self._create_new_bill_identity()

        self.bill_id_label.setText(self.bill_id)
        self.datetime_label.setText(self.bill_datetime)

        self.cash_radio.setChecked(True)

        self._updating_table = True

        try:

            self.bill_table.setRowCount(0)

            for _ in range(INITIAL_ROWS):
                self._append_blank_row()

        finally:
            self._updating_table = False

        self._refresh_totals()

        self._show_status(
            "New bill started. Ready for the next customer."
        )

    # =====================================================
    # BILLING HISTORY
    # =====================================================

    def _load_bill_history(self):

        connection = get_connection()

        try:

            rows = connection.execute(
                """
                SELECT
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
                WHERE s.store_id = ?
                GROUP BY s.sale_id
                ORDER BY s.occurred_at DESC
                LIMIT 50
                """,
                (self.store_id,),
            ).fetchall()

            records = [
                dict(row)
                for row in rows
            ]

        except Exception as exc:

            records = []

            print(
                f"Billing history error: {exc}"
            )

        finally:
            connection.close()

        self.history_table.setRowCount(
            len(records)
        )

        for row, sale in enumerate(records):

            values = (
                sale.get("invoice_number", ""),
                sale.get("occurred_at", ""),
                sale.get("payment_method", "-"),
                f"₹ {sale.get('total_paise', 0) / 100:,.2f}",
                sale.get("status", ""),
            )

            for column, value in enumerate(values):

                self.history_table.setItem(
                    row,
                    column,
                    QTableWidgetItem(str(value)),
                )

    # =====================================================
    # STATUS
    # =====================================================

    def _show_status(self, message: str):

        self.status_label.setText(message)
