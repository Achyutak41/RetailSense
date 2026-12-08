from __future__ import annotations

import json
import re
import unicodedata
import uuid

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable

from local_storage.database import (
    DB_PATH,
    get_connection,
    transaction,
)


class StockCatalogueError(Exception):
    """Base error for stock catalogue operations."""


class InvalidImportRowError(StockCatalogueError):
    pass


class AmbiguousProductMatchError(StockCatalogueError):
    pass


class PriceDecisionRequiredError(StockCatalogueError):
    pass


@dataclass(frozen=True)
class ImportMatch:
    draft_index: int
    product_name: str
    product_id: str | None
    existing_stock: Decimal | None
    existing_purchase_price_paise: int | None
    incoming_quantity: Decimal
    incoming_purchase_price_paise: int
    ambiguous: bool = False
    matching_count: int = 0


@dataclass(frozen=True)
class StockImportSummary:
    import_id: str
    created_products: int
    updated_products: int
    total_quantity_added: Decimal
    purchase_prices_updated: int
    purchase_prices_preserved: int


def normalize_product_name(name: str) -> str:

    value = unicodedata.normalize("NFKC", name)
    value = value.casefold()

    value = re.sub(
        r"[\W_]+",
        " ",
        value,
        flags=re.UNICODE,
    )

    return re.sub(r"\s+", " ", value).strip()


def calculate_selling_price_paise(
    purchase_price_paise: int,
    discount_percentage_basis_points: int,
) -> int:
    """
    Example:
        Purchase price = 10000 paise (₹100)
        Discount basis points = 1000 (10.00%)
        Selling price = 9000 paise (₹90)
    """

    if purchase_price_paise < 0:
        raise ValueError("Purchase price cannot be negative.")

    if not 0 <= discount_percentage_basis_points <= 10000:
        raise ValueError(
            "Discount must be between 0.00% and 100.00%."
        )

    numerator = (
        purchase_price_paise
        * (10000 - discount_percentage_basis_points)
    )

    return (numerator + 5000) // 10000


def _draft_values(draft, index: int):
    """
    ProductDraft currently uses mrp_paise internally.
    Its uploaded price is treated as purchase price here.
    """

    name = str(getattr(draft, "name", "")).strip()

    quantity = getattr(draft, "quantity", None)

    purchase_price = getattr(
        draft,
        "mrp_paise",
        None,
    )

    price_values = getattr(
        draft,
        "mrp_values_paise",
        [],
    )

    if not name:
        raise InvalidImportRowError(
            f"Row {index + 1}: product name is missing."
        )

    if quantity is None:
        raise InvalidImportRowError(
            f"{name}: quantity is missing or invalid."
        )

    try:
        quantity = Decimal(str(quantity))
    except InvalidOperation as exc:
        raise InvalidImportRowError(
            f"{name}: quantity is invalid."
        ) from exc

    if not quantity.is_finite() or quantity <= 0:
        raise InvalidImportRowError(
            f"{name}: quantity must be greater than zero."
        )

    if purchase_price is None:
        raise InvalidImportRowError(
            f"{name}: purchase price is missing or unresolved."
        )

    if len(set(price_values)) > 1:
        raise InvalidImportRowError(
            f"{name}: multiple purchase prices were detected. "
            "Edit and confirm one price before importing."
        )

    purchase_price = int(purchase_price)

    if purchase_price < 0:
        raise InvalidImportRowError(
            f"{name}: purchase price cannot be negative."
        )

    return name, quantity, purchase_price


def _load_store_products(connection, store_id: str):
    rows = connection.execute(
        """
        SELECT
            p.product_id,
            p.name,
            p.barcode,
            p.sku,
            p.purchase_price_paise,
            p.selling_price_paise,
            p.discount_percentage_basis_points,
            i.quantity_on_hand,
            i.reorder_level
        FROM products AS p
        JOIN inventory AS i
            ON i.product_id = p.product_id
        WHERE p.store_id = ?
          AND p.is_active = 1
        ORDER BY p.name COLLATE NOCASE
        """,
        (store_id,),
    ).fetchall()

    index = {}

    for row in rows:

        key = normalize_product_name(row["name"])

        index.setdefault(key, []).append(dict(row))

    return index


def preview_stock_import(
    *,
    store_id: str,
    products: Iterable,
    db_path=DB_PATH,
) -> list[ImportMatch]:
    """
    Match imported product names against saved inventory.
    Does not modify the database.
    """

    drafts = list(products)

    connection = get_connection(db_path)

    try:
        existing_index = _load_store_products(
            connection,
            store_id,
        )

        matches = []

        for index, draft in enumerate(drafts):

            name, quantity, purchase_price = _draft_values(
                draft,
                index,
            )

            key = normalize_product_name(name)

            candidates = existing_index.get(key, [])

            if len(candidates) > 1:

                matches.append(
                    ImportMatch(
                        draft_index=index,
                        product_name=name,
                        product_id=None,
                        existing_stock=None,
                        existing_purchase_price_paise=None,
                        incoming_quantity=quantity,
                        incoming_purchase_price_paise=purchase_price,
                        ambiguous=True,
                        matching_count=len(candidates),
                    )
                )

            elif len(candidates) == 1:

                existing = candidates[0]

                matches.append(
                    ImportMatch(
                        draft_index=index,
                        product_name=name,
                        product_id=existing["product_id"],
                        existing_stock=Decimal(
                            str(existing["quantity_on_hand"])
                        ),
                        existing_purchase_price_paise=int(
                            existing["purchase_price_paise"]
                        ),
                        incoming_quantity=quantity,
                        incoming_purchase_price_paise=purchase_price,
                    )
                )

            else:

                matches.append(
                    ImportMatch(
                        draft_index=index,
                        product_name=name,
                        product_id=None,
                        existing_stock=None,
                        existing_purchase_price_paise=None,
                        incoming_quantity=quantity,
                        incoming_purchase_price_paise=purchase_price,
                    )
                )

        return matches

    finally:
        connection.close()


def commit_stock_import(
    *,
    tenant_id: str,
    store_id: str,
    products: Iterable,
    price_decisions: dict[int, str] | None = None,
    actor_id: str | None = None,
    db_path=DB_PATH,
) -> StockImportSummary:
    """
    Commit the complete confirmed stock import in one transaction.

    price_decisions:
        {draft_index: "update"}  -> update purchase price
        {draft_index: "keep"}    -> preserve existing purchase price

    New products are created with a 0.00% discount initially.
    """

    drafts = list(products)

    if not drafts:
        raise InvalidImportRowError(
            "There are no products to import."
        )

    price_decisions = price_decisions or {}

    prepared = []

    seen_names = set()

    for index, draft in enumerate(drafts):

        name, quantity, purchase_price = _draft_values(
            draft,
            index,
        )

        key = normalize_product_name(name)

        if key in seen_names:
            raise InvalidImportRowError(
                f"Duplicate row '{name}' remains in the import. "
                "Consolidate duplicates before committing."
            )

        seen_names.add(key)

        prepared.append(
            {
                "index": index,
                "name": name,
                "key": key,
                "quantity": quantity,
                "purchase_price_paise": purchase_price,
            }
        )

    import_id = str(uuid.uuid4())

    created_count = 0
    updated_count = 0
    price_updated_count = 0
    price_preserved_count = 0
    total_quantity = Decimal("0")

    with transaction(db_path) as connection:

        store = connection.execute(
            """
            SELECT 1
            FROM stores
            WHERE store_id = ?
              AND tenant_id = ?
            """,
            (store_id, tenant_id),
        ).fetchone()

        if store is None:
            raise StockCatalogueError(
                "The selected store does not belong to this business."
            )

        existing_index = _load_store_products(
            connection,
            store_id,
        )

        # Validate every match and price decision before any write.
        resolved = []

        for item in prepared:

            candidates = existing_index.get(
                item["key"],
                [],
            )

            if len(candidates) > 1:

                raise AmbiguousProductMatchError(
                    f"'{item['name']}' matches multiple saved products. "
                    "Resolve the existing product records before importing."
                )

            if not candidates:

                resolved.append(
                    (item, None, "new")
                )

                continue

            existing = candidates[0]

            old_price = int(
                existing["purchase_price_paise"]
            )

            new_price = item["purchase_price_paise"]

            if old_price == new_price:

                price_action = "same"

            else:

                price_action = price_decisions.get(
                    item["index"]
                )

                if price_action not in {"update", "keep"}:

                    raise PriceDecisionRequiredError(
                        f"Choose whether to update or preserve the "
                        f"purchase price for '{item['name']}'."
                    )

            resolved.append(
                (item, existing, price_action)
            )

        # All rows are valid. Begin the writes.

        for item, existing, price_action in resolved:

            quantity = item["quantity"]
            purchase_price = item["purchase_price_paise"]

            if existing is None:

                product_id = str(uuid.uuid4())

                discount_basis_points = 0

                selling_price = calculate_selling_price_paise(
                    purchase_price,
                    discount_basis_points,
                )

                connection.execute(
                    """
                    INSERT INTO products (
                        product_id,
                        tenant_id,
                        store_id,
                        barcode,
                        sku,
                        name,
                        selling_price_paise,
                        purchase_price_paise,
                        tax_rate_basis_points,
                        discount_percentage_basis_points
                    )
                    VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, 0, ?)
                    """,
                    (
                        product_id,
                        tenant_id,
                        store_id,
                        item["name"],
                        selling_price,
                        purchase_price,
                        discount_basis_points,
                    ),
                )

                connection.execute(
                    """
                    INSERT INTO inventory (
                        product_id,
                        quantity_on_hand,
                        reorder_level
                    )
                    VALUES (?, ?, 0)
                    """,
                    (
                        product_id,
                        float(quantity),
                    ),
                )

                created_count += 1

                movement_type = "stock_import_new_product"

                old_quantity = Decimal("0")

                price_updated_count += 1

            else:

                product_id = existing["product_id"]

                old_quantity = Decimal(
                    str(existing["quantity_on_hand"])
                )

                new_quantity = old_quantity + quantity

                connection.execute(
                    """
                    UPDATE inventory
                    SET quantity_on_hand = ?,
                        updated_at = strftime(
                            '%Y-%m-%dT%H:%M:%fZ', 'now'
                        )
                    WHERE product_id = ?
                    """,
                    (
                        float(new_quantity),
                        product_id,
                    ),
                )

                if price_action == "update":

                    discount_basis_points = int(
                        existing["discount_percentage_basis_points"]
                    )

                    selling_price = calculate_selling_price_paise(
                        purchase_price,
                        discount_basis_points,
                    )

                    connection.execute(
                        """
                        UPDATE products
                        SET purchase_price_paise = ?,
                            selling_price_paise = ?,
                            updated_at = strftime(
                                '%Y-%m-%dT%H:%M:%fZ', 'now'
                            )
                        WHERE product_id = ?
                        """,
                        (
                            purchase_price,
                            selling_price,
                            product_id,
                        ),
                    )

                    price_updated_count += 1

                elif price_action == "keep":

                    price_preserved_count += 1

                updated_count += 1

                movement_type = "stock_import_existing_product"

            connection.execute(
                """
                INSERT INTO inventory_movements (
                    movement_id,
                    product_id,
                    store_id,
                    movement_type,
                    quantity_delta,
                    reference_type,
                    reference_id
                )
                VALUES (?, ?, ?, ?, ?, 'stock_import', ?)
                """,
                (
                    str(uuid.uuid4()),
                    product_id,
                    store_id,
                    movement_type,
                    float(quantity),
                    import_id,
                ),
            )

            connection.execute(
                """
                INSERT INTO audit_log (
                    audit_id,
                    tenant_id,
                    store_id,
                    actor_id,
                    action,
                    entity_type,
                    entity_id,
                    details_json
                )
                VALUES (?, ?, ?, ?, 'stock_imported', 'product', ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    tenant_id,
                    store_id,
                    actor_id,
                    product_id,
                    json.dumps(
                        {
                            "import_id": import_id,
                            "product_name": item["name"],
                            "quantity_before": str(old_quantity),
                            "quantity_added": str(quantity),
                            "purchase_price_paise": purchase_price,
                            "price_action": price_action,
                        }
                    ),
                ),
            )

            total_quantity += quantity

    return StockImportSummary(
        import_id=import_id,
        created_products=created_count,
        updated_products=updated_count,
        total_quantity_added=total_quantity,
        purchase_prices_updated=price_updated_count,
        purchase_prices_preserved=price_preserved_count,
    )


def list_inventory_products(
    *,
    store_id: str,
    search_text: str = "",
    limit: int = 500,
    db_path=DB_PATH,
) -> list[dict]:

    if not 1 <= limit <= 5000:
        raise ValueError("Limit must be between 1 and 5000.")

    connection = get_connection(db_path)

    try:

        term = f"%{search_text.strip()}%"

        rows = connection.execute(
            """
            SELECT
                p.*,
                i.quantity_on_hand,
                i.reorder_level
            FROM products AS p
            JOIN inventory AS i
                ON i.product_id = p.product_id
            WHERE p.store_id = ?
              AND p.is_active = 1
              AND (
                    ? = ''
                    OR p.name LIKE ?
                    OR COALESCE(p.barcode, '') LIKE ?
                    OR COALESCE(p.sku, '') LIKE ?
              )
            ORDER BY p.name COLLATE NOCASE
            LIMIT ?
            """,
            (
                store_id,
                search_text.strip(),
                term,
                term,
                term,
                limit,
            ),
        ).fetchall()

        return [dict(row) for row in rows]

    finally:
        connection.close()


def update_product_discount_percentage(
    *,
    product_id: str,
    store_id: str,
    discount_percentage: Decimal | str | float,
    actor_id: str | None = None,
    db_path=DB_PATH,
) -> dict:
    """
    Discount is entered as a percentage, e.g. 10.00.

    It is stored as basis points:
        10.00% -> 1000
        12.50% -> 1250
    """

    try:
        percentage = Decimal(str(discount_percentage))
    except InvalidOperation as exc:
        raise ValueError("Discount percentage is invalid.") from exc

    if (
        not percentage.is_finite()
        or percentage < 0
        or percentage > 100
    ):
        raise ValueError(
            "Discount must be between 0.00% and 100.00%."
        )

    basis_points = int(
        (percentage * 100).quantize(
            Decimal("1"),
            rounding=ROUND_HALF_UP,
        )
    )

    with transaction(db_path) as connection:

        row = connection.execute(
            """
            SELECT
                p.tenant_id,
                p.store_id,
                p.purchase_price_paise
            FROM products AS p
            WHERE p.product_id = ?
              AND p.store_id = ?
              AND p.is_active = 1
            """,
            (
                product_id,
                store_id,
            ),
        ).fetchone()

        if row is None:
            raise StockCatalogueError(
                "Product was not found in this store."
            )

        purchase_price = int(
            row["purchase_price_paise"]
        )

        selling_price = calculate_selling_price_paise(
            purchase_price,
            basis_points,
        )

        connection.execute(
            """
            UPDATE products
            SET discount_percentage_basis_points = ?,
                selling_price_paise = ?,
                updated_at = strftime(
                    '%Y-%m-%dT%H:%M:%fZ', 'now'
                )
            WHERE product_id = ?
            """,
            (
                basis_points,
                selling_price,
                product_id,
            ),
        )

        connection.execute(
            """
            INSERT INTO audit_log (
                audit_id,
                tenant_id,
                store_id,
                actor_id,
                action,
                entity_type,
                entity_id,
                details_json
            )
            VALUES (?, ?, ?, ?, 'product_discount_updated',
                    'product', ?, ?)
            """,
            (
                str(uuid.uuid4()),
                row["tenant_id"],
                row["store_id"],
                actor_id,
                product_id,
                json.dumps(
                    {
                        "discount_percentage": str(percentage),
                        "discount_basis_points": basis_points,
                        "purchase_price_paise": purchase_price,
                        "selling_price_paise": selling_price,
                    }
                ),
            ),
        )

    return {
        "product_id": product_id,
        "discount_percentage_basis_points": basis_points,
        "purchase_price_paise": purchase_price,
        "selling_price_paise": selling_price,
    }