"""Drop-in replacement for ProductAutocompleteDelegate in desktop/ui/billing.py.

Apply this focused patch:
1. Add QEvent and QPoint to the PySide6.QtCore imports.
2. Add QListWidget and QListWidgetItem to the PySide6.QtWidgets imports.
3. Replace the existing ProductAutocompleteDelegate class with this class.
4. In BillingScreen._build_ui(), after the existing delegate setup, connect:
       self.bill_table.cellClicked.connect(self._open_product_editor_on_click)
5. Add the _open_product_editor_on_click method shown at the bottom of this file
   inside BillingScreen.

This uses a real QListWidget popup instead of QCompleter. Search is performed by
product_service.search_products(), which reads persisted products and inventory.
"""

from PySide6.QtCore import Qt, QTimer, Signal, QEvent, QPoint
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QStyledItemDelegate,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
)

from desktop.services.product_service import search_products, find_product_by_barcode


class ProductAutocompleteDelegate(QStyledItemDelegate):
    """Database-backed live autocomplete for Item Code and Item Name cells."""

    product_selected = Signal(int, object)
    status_message = Signal(str)

    def __init__(self, store_id: str, parent=None):
        super().__init__(parent)
        self.store_id = store_id
        self.editors = {}

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        editor.setClearButtonEnabled(True)

        popup = QListWidget(None)
        popup.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        popup.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        popup.setMaximumHeight(280)
        popup.setStyleSheet(
            "QListWidget { background:#303030; color:white; border:1px solid #666; }"
            "QListWidget::item { padding:7px; }"
            "QListWidget::item:selected { background:#2563eb; }"
        )

        timer = QTimer(editor)
        timer.setSingleShot(True)
        timer.setInterval(180)

        context = {
            "row": index.row(),
            "column": index.column(),
            "popup": popup,
            "timer": timer,
            "products": [],
        }
        key = id(editor)
        self.editors[key] = context

        timer.timeout.connect(lambda e=editor: self._run_lookup(e))
        editor.textEdited.connect(lambda text, e=editor: self._schedule_lookup(e, text))
        editor.installEventFilter(self)
        popup.itemClicked.connect(lambda item, e=editor: self._select_item(e, item))
        editor.destroyed.connect(lambda *_args, k=key, p=popup: self._cleanup_editor(k, p))

        return editor

    def setEditorData(self, editor, index):
        value = index.data(Qt.ItemDataRole.EditRole)
        editor.setText(str(value or ""))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, editor.text().strip(), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)

    def _cleanup_editor(self, key, popup):
        self.editors.pop(key, None)
        popup.close()
        popup.deleteLater()

    def _context(self, editor):
        return self.editors.get(id(editor))

    def _schedule_lookup(self, editor, text):
        context = self._context(editor)
        if context is None:
            return
        context["timer"].stop()
        if not text.strip():
            context["popup"].hide()
            return
        context["timer"].start()

    def _run_lookup(self, editor):
        context = self._context(editor)
        if context is None:
            return

        query = editor.text().strip()
        if not query:
            context["popup"].hide()
            return

        try:
            # This searches the saved products created by Stock Registration.
            products = search_products(
                store_id=self.store_id,
                search_text=query,
                limit=30,
            )
        except Exception as exc:
            context["popup"].hide()
            self.status_message.emit(f"Product autocomplete failed: {exc}")
            return

        context["products"] = products
        popup = context["popup"]
        popup.clear()

        for product in products:
            code = product.get("barcode") or product.get("sku") or "No code"
            price_paise = int(product.get("selling_price_paise") or 0)
            stock = product.get("quantity_on_hand", 0)
            display = (
                f"{product.get('name', '')}   |   Code: {code}   |   "
                f"Selling: ₹{price_paise / 100:.2f}   |   Stock: {stock}"
            )
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, product)
            popup.addItem(item)

        if not products:
            popup.hide()
            self.status_message.emit(f"No saved inventory item matches '{query}'.")
            return

        popup.setCurrentRow(0)
        row_height = max(34, popup.sizeHintForRow(0))
        height = min(280, row_height * min(len(products), 8) + 4)
        popup.setFixedSize(max(420, editor.width()), height)
        popup.move(editor.mapToGlobal(QPoint(0, editor.height())))
        editor.setFocus()
        popup.show()
        popup.raise_()
        self.status_message.emit(f"Found {len(products)} saved inventory match(es). Use ↑/↓ and Enter.")

    def eventFilter(self, watched, event):
        context = self._context(watched) if isinstance(watched, QLineEdit) else None
        if context is not None and event.type() == QEvent.Type.KeyPress:
            popup = context["popup"]
            key = event.key()

            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and popup.isVisible():
                count = popup.count()
                if count:
                    current = popup.currentRow()
                    step = 1 if key == Qt.Key.Key_Down else -1
                    popup.setCurrentRow(max(0, min(count - 1, current + step)))
                    return True

            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if popup.isVisible() and popup.currentItem() is not None:
                    self._select_item(watched, popup.currentItem())
                    return True
                # Support a scanner that sends Enter after a barcode.
                if context["column"] == 1 and watched.text().strip():
                    self._lookup_exact_barcode(watched)
                    return True

            if key == Qt.Key.Key_Escape and popup.isVisible():
                popup.hide()
                return True

        return super().eventFilter(watched, event)

    def _select_item(self, editor, item):
        context = self._context(editor)
        if context is None or item is None:
            return
        product = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(product, dict):
            return

        column = context["column"]
        if column == 1:
            text = product.get("barcode") or product.get("sku") or ""
        else:
            text = product.get("name", "")

        row = context["row"]
        editor.setText(text)
        context["popup"].hide()
        self.commitData.emit(editor)
        self.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)
        self.product_selected.emit(row, product)

    def _lookup_exact_barcode(self, editor):
        context = self._context(editor)
        if context is None:
            return
        barcode = editor.text().strip()
        try:
            product = find_product_by_barcode(store_id=self.store_id, barcode=barcode)
        except Exception as exc:
            self.status_message.emit(f"Barcode lookup failed: {exc}")
            return

        if product is None:
            self._run_lookup(editor)
            self.status_message.emit(f"Barcode '{barcode}' was not found. Choose a suggestion.")
            return

        row = context["row"]
        editor.setText(barcode)
        context["popup"].hide()
        self.commitData.emit(editor)
        self.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)
        self.product_selected.emit(row, product)


def _open_product_editor_on_click(self, row: int, column: int):
    """Open Item Code/Item Name editing on the first click."""
    if column not in (1, 2):
        return
    item = self.bill_table.item(row, column)
    if item is None or not (item.flags() & Qt.ItemFlag.ItemIsEditable):
        return
    QTimer.singleShot(0, lambda r=row, c=column: self.bill_table.editItem(self.bill_table.item(r, c)))
