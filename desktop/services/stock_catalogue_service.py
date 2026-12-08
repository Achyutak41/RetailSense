from __future__ import annotations

import csv
import json
import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable

from local_storage.database import DB_PATH, get_connection, transaction


class StockCatalogueError(Exception):
    """Base error for saved stock-catalogue operations."""


class InvalidImportRowError(StockCatalogueError):
    """Raised when an import row cannot safely be saved."""


class AmbiguousProductMatchError(StockCatalogueError):
    """Raised when a product name matches multiple saved products."""


class PriceDecisionRequiredError(StockCatalogueError):
    """Raised when an existing product's purchase price needs a decision."""


@dataclass
class ProductDraft:
    name: str
    barcode: str | None = None
    quantity: Decimal | None = None
    mrp_paise: int | None = None
    brand: str | None = None
    package_size: str | None = None
    source_names: list[str] = field(default_factory=list)
    source_types: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    mrp_values_paise: list[int] = field(default_factory=list)
    match_method: str | None = None

    @property
    def needs_review(self) -> bool:
        return bool(self.review_reasons)


@dataclass(frozen=True)
class ImportMatch:
    draft_index: int
    product_name: str
    product_id: str | None
    existing_purchase_price_paise: int | None
    incoming_purchase_price_paise: int
    matching_count: int = 0
    ambiguous: bool = False


@dataclass(frozen=True)
class StockImportSummary:
    import_id: str
    created_products: int
    updated_products: int
    total_quantity_added: Decimal
    purchase_prices_updated: int
    purchase_prices_preserved: int


def normalize_product_name(value: str | None) -> str:
    """Normalize punctuation/case/spacing while retaining variant words."""
    if not value:
        return ""
    value = value.casefold().strip()
    value = re.sub(r"[^\w]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def _parse_decimal(value: str) -> Decimal:
    cleaned = value.strip().replace(",", "").replace("₹", "")
    cleaned = re.sub(r"^rs\.?\s*", "", cleaned, flags=re.IGNORECASE)
    number = Decimal(cleaned)
    if not number.is_finite():
        raise InvalidOperation
    return number


def _to_paise(value: str) -> int:
    amount = _parse_decimal(value)
    if amount < 0:
        raise InvalidOperation
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _normalise_header(value: str) -> str:
    value = value.casefold().strip()
    value = re.sub(r"[_\-]+", " ", value)
    value = re.sub(r"[^a-z0-9 ]+", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _header_row(row: list[str]) -> bool:
    if len(row) != 3:
        return False
    values = [_normalise_header(value) for value in row]
    name_aliases = {"product name", "item name", "item", "product", "name"}
    qty_aliases = {"quantity", "qty", "qnty", "stock qty"}
    price_aliases = {"price", "purchase price", "mrp", "mrp price", "unit price"}
    return (
        values[0] in name_aliases
        and values[1] in qty_aliases
        and values[2] in price_aliases
    )


def _choose_delimiter(text: str) -> str:
    sample = "\n".join(line for line in text.splitlines()[:15] if line.strip())
    if "|" in sample:
        return "|"
    if "\t" in sample:
        return "\t"
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;").delimiter
    except csv.Error:
        return ","


def parse_product_text(
    text: str,
    *,
    source_name: str = "WhatsApp text",
    source_type: str = "whatsapp_text",
) -> tuple[list[ProductDraft], list[str]]:
    drafts: list[ProductDraft] = []
    warnings: list[str] = []
    if not text or not text.strip():
        return drafts, [f"{source_name}: input is empty."]

    delimiter = _choose_delimiter(text)
    try:
        rows = list(csv.reader(text.splitlines(), delimiter=delimiter, skipinitialspace=True))
    except csv.Error as exc:
        return drafts, [f"{source_name}: could not parse input: {exc}"]

    for row_number, cells in enumerate(rows, start=1):
        cells = [cell.strip() for cell in cells]
        if not cells or not any(cells):
            continue
        if row_number == 1 and _header_row(cells):
            continue
        if len(cells) != 3:
            warnings.append(
                f"{source_name}, row {row_number}: expected exactly "
                "Product Name | Quantity | Purchase Price."
            )
            continue

        name, quantity_text, price_text = cells
        if not name:
            warnings.append(f"{source_name}, row {row_number}: product name is missing.")
            continue

        draft = ProductDraft(
            name=name,
            quantity=None,
            mrp_paise=None,
            source_names=[source_name],
            source_types=[source_type],
        )
        try:
            quantity = _parse_decimal(quantity_text)
            if quantity <= 0:
                raise InvalidOperation
            draft.quantity = quantity
        except (InvalidOperation, ValueError):
            draft.review_reasons.append("Quantity is missing or invalid.")

        try:
            draft.mrp_paise = _to_paise(price_text)
            draft.mrp_values_paise = [draft.mrp_paise]
        except (InvalidOperation, ValueError):
            draft.review_reasons.append("Purchase price is missing or invalid.")

        drafts.append(draft)

    if not drafts:
        warnings.append(
            f"{source_name}: no valid rows found. Expected "
            "Product Name | Quantity | Purchase Price."
        )
    return drafts, warnings


def extract_single_source(source: object):
    """Read one WhatsApp-text or CSV source from the Stock Registration UI."""
    source_type = getattr(source, "source_type", "")
    source_name = getattr(source, "display_name", "Stock import")

    if source_type == "whatsapp_text":
        text = getattr(source, "content", None) or ""
    elif source_type == "csv_file":
        path_value = getattr(source, "file_path", None)
        if not path_value:
            return _ExtractionResult([], [f"{source_name}: CSV path is missing."])
        path = Path(path_value)
        if not path.is_file():
            return _ExtractionResult([], [f"{source_name}: CSV file does not exist."])
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = path.read_text(encoding="cp1252")
        except OSError as exc:
            return _ExtractionResult([], [f"{source_name}: could not read CSV: {exc}"])
    else:
        return _ExtractionResult([], [f"{source_name}: unsupported input. Use WhatsApp text or CSV."])

    products, warnings = parse_product_text(
        text,
        source_name=source_name,
        source_type=source_type,
    )
    return _ExtractionResult(products, warnings)


@dataclass
class _ExtractionResult:
    products: list[ProductDraft]
    warnings: list[str]


def consolidate_products(products: Iterable[ProductDraft]) -> list[ProductDraft]:
    """
    Merge duplicate product names into one preview row.

    Policy: add quantities and keep the first valid purchase price. Later
    duplicate rows do not change that price or generate a price conflict.
    Variant words (Small, Medium, Large, Premium) remain part of the name.
    """
    combined: dict[str, ProductDraft] = {}
    result: list[ProductDraft] = []

    for incoming in products:
        key = normalize_product_name(incoming.name)
        if not key:
            if "Product name is empty." not in incoming.review_reasons:
                incoming.review_reasons.append("Product name is empty.")
            result.append(incoming)
            continue

        target = combined.get(key)
        if target is None:
            # First row is the canonical row for the normalized product name.
            incoming.mrp_values_paise = (
                [incoming.mrp_paise] if incoming.mrp_paise is not None else []
            )
            combined[key] = incoming
            result.append(incoming)
            continue

        # Same product: aggregate stock quantity.
        if target.quantity is None or incoming.quantity is None:
            target.quantity = None
            reason = "Quantity is missing or invalid in one of the merged rows."
            if reason not in target.review_reasons:
                target.review_reasons.append(reason)
        else:
            target.quantity += incoming.quantity

        # Keep the first valid price. If the first row had an invalid price,
        # use the first later valid duplicate price.
        if target.mrp_paise is None and incoming.mrp_paise is not None:
            target.mrp_paise = incoming.mrp_paise
        target.mrp_values_paise = (
            [target.mrp_paise] if target.mrp_paise is not None else []
        )

        for source in incoming.source_names:
            if source not in target.source_names:
                target.source_names.append(source)
        for source_type in incoming.source_types:
            if source_type not in target.source_types:
                target.source_types.append(source_type)
        for reason in incoming.review_reasons:
            # A price difference is resolved by the first-valid-price policy.
            if "purchase price differs between merged rows" in reason.casefold():
                continue
            if reason not in target.review_reasons:
                target.review_reasons.append(reason)

        target.match_method = "exact_normalized_name"

    return result


def calculate_selling_price_paise(purchase_price_paise: int, discount_percentage_basis_points: int) -> int:
    if not 0 <= discount_percentage_basis_points <= 10000:
        raise ValueError("Discount percentage must be between 0.00 and 100.00.")
    result = Decimal(purchase_price_paise) * Decimal(10000 - discount_percentage_basis_points) / Decimal(10000)
    return int(result.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _draft_values(products: Iterable[ProductDraft]) -> list[tuple[int, ProductDraft, Decimal, int]]:
    rows = []
    for index, product in enumerate(products):
        name = (product.name or "").strip()
        if not name:
            raise InvalidImportRowError(f"Row {index + 1}: product name is required.")
        if product.quantity is None:
            raise InvalidImportRowError(f"{name}: quantity is missing or invalid.")
        try:
            quantity = Decimal(str(product.quantity))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise InvalidImportRowError(f"{name}: invalid quantity.") from exc
        if not quantity.is_finite() or quantity <= 0:
            raise InvalidImportRowError(f"{name}: quantity must be greater than zero.")
        if product.mrp_paise is None:
            raise InvalidImportRowError(f"{name}: purchase price is missing or invalid.")
        # Duplicate consolidation already selected the canonical first-valid price.
        if product.mrp_paise is not None:
            product.mrp_values_paise = [product.mrp_paise]
        if not isinstance(product.mrp_paise, int) or product.mrp_paise < 0:
            raise InvalidImportRowError(f"{name}: purchase price must be zero or greater.")
        rows.append((index, product, quantity, product.mrp_paise))
    return rows


def _find_matching_products(connection, store_id: str, name: str):
    rows = connection.execute(
        """SELECT p.product_id, p.name, p.purchase_price_paise,
                  p.discount_percentage_basis_points
           FROM products p
           WHERE p.store_id = ? AND p.is_active = 1""",
        (store_id,),
    ).fetchall()
    key = normalize_product_name(name)
    return [row for row in rows if normalize_product_name(row["name"]) == key]


def preview_stock_import(*, store_id: str, products: Iterable[ProductDraft], db_path=DB_PATH) -> list[ImportMatch]:
    rows = _draft_values(products)
    connection = get_connection(db_path)
    try:
        result: list[ImportMatch] = []
        for index, product, _quantity, incoming_price in rows:
            matches = _find_matching_products(connection, store_id, product.name)
            if len(matches) > 1:
                result.append(ImportMatch(index, product.name, None, None, incoming_price, len(matches), True))
            elif len(matches) == 1:
                match = matches[0]
                result.append(ImportMatch(
                    index,
                    product.name,
                    match["product_id"],
                    int(match["purchase_price_paise"]),
                    incoming_price,
                    1,
                    False,
                ))
            else:
                result.append(ImportMatch(index, product.name, None, None, incoming_price, 0, False))
        return result
    finally:
        connection.close()


def commit_stock_import(
    *,
    tenant_id: str,
    store_id: str,
    products: Iterable[ProductDraft],
    price_decisions: dict[int, str] | None = None,
    actor_id: str | None = None,
    db_path=DB_PATH,
) -> StockImportSummary:
    rows = _draft_values(products)
    decisions = price_decisions or {}
    import_id = str(uuid.uuid4())
    created = updated = price_updated = price_preserved = 0
    total_quantity = Decimal("0")

    with transaction(db_path) as connection:
        store = connection.execute(
            "SELECT 1 FROM stores WHERE store_id = ? AND tenant_id = ?",
            (store_id, tenant_id),
        ).fetchone()
        if store is None:
            raise StockCatalogueError("The selected store does not belong to this tenant.")

        # Validate every match and price decision before making any write.
        validated = []
        for index, product, quantity, incoming_price in rows:
            matches = _find_matching_products(connection, store_id, product.name)
            if len(matches) > 1:
                raise AmbiguousProductMatchError(
                    f"'{product.name}' matches {len(matches)} saved products. Resolve the duplicate records first."
                )
            if len(matches) == 1:
                match = matches[0]
                old_price = int(match["purchase_price_paise"])
                decision = decisions.get(index)
                if old_price != incoming_price and decision not in {"update", "keep"}:
                    raise PriceDecisionRequiredError(
                        f"Choose whether to update or keep the purchase price for '{product.name}'."
                    )
                validated.append((index, product, quantity, incoming_price, match, decision))
            else:
                validated.append((index, product, quantity, incoming_price, None, None))

        for index, product, quantity, incoming_price, match, decision in validated:
            if match is None:
                product_id = str(uuid.uuid4())
                discount_bps = 0
                selling_price = calculate_selling_price_paise(incoming_price, discount_bps)
                connection.execute(
                    """INSERT INTO products
                       (product_id, tenant_id, store_id, barcode, sku, name,
                        selling_price_paise, purchase_price_paise,
                        tax_rate_basis_points, discount_percentage_basis_points)
                       VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, 0, ?)""",
                    (product_id, tenant_id, store_id, product.name.strip(), selling_price, incoming_price, discount_bps),
                )
                connection.execute(
                    "INSERT INTO inventory (product_id, quantity_on_hand, reorder_level) VALUES (?, ?, 0)",
                    (product_id, float(quantity)),
                )
                created += 1
                movement_type = "stock_import_new_product"
            else:
                product_id = match["product_id"]
                current_discount_bps = int(match["discount_percentage_basis_points"])
                if int(match["purchase_price_paise"]) != incoming_price:
                    if decision == "update":
                        selling_price = calculate_selling_price_paise(incoming_price, current_discount_bps)
                        connection.execute(
                            """UPDATE products
                               SET purchase_price_paise = ?, selling_price_paise = ?,
                                   updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
                               WHERE product_id = ? AND store_id = ?""",
                            (incoming_price, selling_price, product_id, store_id),
                        )
                        price_updated += 1
                    elif decision == "keep":
                        price_preserved += 1
                connection.execute(
                    """UPDATE inventory
                       SET quantity_on_hand = quantity_on_hand + ?,
                           updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
                       WHERE product_id = ?""",
                    (float(quantity), product_id),
                )
                if connection.execute("SELECT changes()").fetchone()[0] == 0:
                    connection.execute(
                        "INSERT INTO inventory (product_id, quantity_on_hand, reorder_level) VALUES (?, ?, 0)",
                        (product_id, float(quantity)),
                    )
                updated += 1
                movement_type = "stock_import_existing_product"

            connection.execute(
                """INSERT INTO inventory_movements
                   (movement_id, product_id, store_id, movement_type, quantity_delta,
                    reference_type, reference_id)
                   VALUES (?, ?, ?, ?, ?, 'stock_import', ?)""",
                (str(uuid.uuid4()), product_id, store_id, movement_type, float(quantity), import_id),
            )
            connection.execute(
                """INSERT INTO audit_log
                   (audit_id, tenant_id, store_id, actor_id, action,
                    entity_type, entity_id, details_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(uuid.uuid4()), tenant_id, store_id, actor_id,
                    "stock_import_saved", "product", product_id,
                    json.dumps({
                        "import_id": import_id,
                        "product_name": product.name,
                        "quantity_added": str(quantity),
                        "incoming_purchase_price_paise": incoming_price,
                        "price_decision": decision or "new_product",
                    }),
                ),
            )
            total_quantity += quantity

    return StockImportSummary(
        import_id=import_id,
        created_products=created,
        updated_products=updated,
        total_quantity_added=total_quantity,
        purchase_prices_updated=price_updated,
        purchase_prices_preserved=price_preserved,
    )


def list_inventory_products(*, store_id: str, search_text: str = "", limit: int = 5000, db_path=DB_PATH):
    safe_limit = max(1, min(int(limit), 10000))
    term = f"%{search_text.strip()}%"
    connection = get_connection(db_path)
    try:
        rows = connection.execute(
            """SELECT p.product_id, p.name, p.purchase_price_paise,
                      p.discount_percentage_basis_points, p.selling_price_paise,
                      i.quantity_on_hand
               FROM products p
               JOIN inventory i ON i.product_id = p.product_id
               WHERE p.store_id = ? AND p.is_active = 1 AND p.name LIKE ? COLLATE NOCASE
               ORDER BY p.name COLLATE NOCASE
               LIMIT ?""",
            (store_id, term, safe_limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def update_product_discount_percentage(
    *, product_id: str, store_id: str, discount_percentage: float | Decimal,
    actor_id: str | None = None, db_path=DB_PATH,
):
    try:
        percentage = Decimal(str(discount_percentage))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Enter a valid discount percentage.") from exc
    if not percentage.is_finite() or percentage < 0 or percentage > 100:
        raise ValueError("Discount percentage must be between 0.00 and 100.00.")

    discount_bps = int((percentage * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    with transaction(db_path) as connection:
        product = connection.execute(
            """SELECT product_id, tenant_id, store_id, name,
                      purchase_price_paise
               FROM products
               WHERE product_id = ? AND store_id = ? AND is_active = 1""",
            (product_id, store_id),
        ).fetchone()
        if product is None:
            raise StockCatalogueError("Saved product was not found in this store.")

        selling_price = calculate_selling_price_paise(
            int(product["purchase_price_paise"]), discount_bps
        )
        connection.execute(
            """UPDATE products
               SET discount_percentage_basis_points = ?, selling_price_paise = ?,
                   updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE product_id = ? AND store_id = ?""",
            (discount_bps, selling_price, product_id, store_id),
        )
        connection.execute(
            """INSERT INTO audit_log
               (audit_id, tenant_id, store_id, actor_id, action,
                entity_type, entity_id, details_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()), product["tenant_id"], store_id, actor_id,
                "product_discount_updated", "product", product_id,
                json.dumps({
                    "discount_percentage": str(percentage),
                    "discount_percentage_basis_points": discount_bps,
                    "purchase_price_paise": int(product["purchase_price_paise"]),
                    "selling_price_paise": selling_price,
                }),
            ),
        )

    return {
        "product_id": product_id,
        "purchase_price_paise": int(product["purchase_price_paise"]),
        "discount_percentage_basis_points": discount_bps,
        "selling_price_paise": selling_price,
    }
