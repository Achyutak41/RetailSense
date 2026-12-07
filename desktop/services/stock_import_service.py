from __future__ import annotations

import csv
import re

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable


class StockImportError(Exception):
    """Base error for stock-import operations."""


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


@dataclass
class ExtractionResult:
    products: list[ProductDraft] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


HEADER_ALIASES = {
    "barcode": {
        "barcode", "item code", "itemcode",
        "product code", "ean", "upc", "gtin"
    },
    "name": {
        "item", "item name", "product",
        "product name", "name", "description"
    },
    "quantity": {
        "qty", "quantity", "qnty",
        "units", "pieces", "pcs", "stock qty"
    },
    "mrp": {
        "mrp", "mrp price", "price",
        "unit price", "retail price"
    },
    "brand": {"brand", "manufacturer"},
    "package_size": {
        "package size", "pack size", "size",
        "net quantity", "weight", "volume"
    },
}


def _clean_header(value: str) -> str:
    value = re.sub(r"[_\-]+", " ", value.strip().lower())
    value = re.sub(r"[^a-z0-9 ]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _parse_decimal(value: str | None) -> Decimal | None:

    if not value:
        return None

    cleaned = value.strip().replace(",", "")

    cleaned = re.sub(
        r"^(?:₹|rs\.?\s*)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()

    if not re.fullmatch(r"\d+(?:\.\d+)?", cleaned):
        return None

    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None

    return number if number.is_finite() else None


def _parse_quantity(value: str | None) -> Decimal | None:

    number = _parse_decimal(value)

    return number if number is not None and number > 0 else None


def _parse_mrp_paise(value: str | None) -> int | None:

    number = _parse_decimal(value)

    if number is None or number < 0:
        return None

    return int(
        (number * 100).quantize(
            Decimal("1"),
            rounding=ROUND_HALF_UP,
        )
    )


def _normalise(value: str | None) -> str | None:

    if not value:
        return None

    result = re.sub(r"[^a-z0-9]+", " ", value.casefold())

    return re.sub(r"\s+", " ", result).strip() or None


def _normalise_barcode(value: str | None) -> str | None:

    if not value:
        return None

    value = re.sub(r"\s+", "", value.strip())

    return value or None


def _add_reason(product: ProductDraft, reason: str) -> None:

    if reason not in product.review_reasons:
        product.review_reasons.append(reason)


def _make_product(
    *,
    name: str,
    barcode: str | None,
    quantity: str | None,
    mrp: str | None,
    brand: str | None,
    package_size: str | None,
    source_name: str,
    source_type: str,
) -> ProductDraft:

    parsed_mrp = _parse_mrp_paise(mrp)

    product = ProductDraft(
        name=name.strip(),
        barcode=_normalise_barcode(barcode),
        quantity=_parse_quantity(quantity),
        mrp_paise=parsed_mrp,
        brand=brand.strip() if brand and brand.strip() else None,
        package_size=(
            package_size.strip()
            if package_size and package_size.strip()
            else None
        ),
        source_names=[source_name],
        source_types=[source_type],
        mrp_values_paise=(
            [parsed_mrp] if parsed_mrp is not None else []
        ),
    )

    if product.quantity is None:
        _add_reason(product, "Quantity is missing or invalid.")

    if product.mrp_paise is None:
        _add_reason(product, "MRP price is missing or invalid.")

    return product


def _choose_delimiter(text: str, forced: str | None = None) -> str:

    if forced:
        return forced

    sample_lines = [
        line for line in text.splitlines()[:20]
        if line.strip()
    ]

    sample = "\n".join(sample_lines)

    if "|" in sample:
        return "|"

    if "\t" in sample:
        return "\t"

    try:
        return csv.Sniffer().sniff(
            sample,
            delimiters=",;",
        ).delimiter
    except csv.Error:
        return ","


def _header_mapping(rows: list[list[str]]):

    for row_index, cells in enumerate(rows[:8]):

        mapping = {}

        for col_index, cell in enumerate(cells):

            header = _clean_header(cell)

            for field_name, aliases in HEADER_ALIASES.items():

                if header in aliases:
                    mapping[field_name] = col_index
                    break

        if (
            "name" in mapping
            and "quantity" in mapping
            and "mrp" in mapping
        ):
            return row_index, mapping

    return None


def parse_product_text(
    text: str,
    *,
    source_name: str = "WhatsApp text",
    source_type: str = "whatsapp_text",
    delimiter: str | None = None,
) -> ExtractionResult:

    if not isinstance(text, str) or not text.strip():
        return ExtractionResult(
            warnings=[f"{source_name}: input is empty."]
        )

    chosen_delimiter = _choose_delimiter(text, delimiter)

    try:
        rows = list(
            csv.reader(
                text.splitlines(),
                delimiter=chosen_delimiter,
                skipinitialspace=True,
            )
        )
    except csv.Error as exc:
        return ExtractionResult(
            warnings=[f"{source_name}: could not parse input: {exc}"]
        )

    header = _header_mapping(rows)

    products = []
    warnings = []

    if header:

        header_row, mapping = header

        for row_number, cells in enumerate(
            rows[header_row + 1:],
            start=header_row + 2,
        ):

            if not any(cell.strip() for cell in cells):
                continue

            def get(field_name):

                index = mapping.get(field_name)

                if index is None or index >= len(cells):
                    return None

                return cells[index].strip() or None

            name = get("name")

            if not name:
                warnings.append(
                    f"{source_name}, row {row_number}: "
                    "product name missing."
                )
                continue

            products.append(
                _make_product(
                    name=name,
                    barcode=get("barcode"),
                    quantity=get("quantity"),
                    mrp=get("mrp"),
                    brand=get("brand"),
                    package_size=get("package_size"),
                    source_name=source_name,
                    source_type=source_type,
                )
            )

    else:

        for row_number, cells in enumerate(rows, start=1):

            cells = [cell.strip() for cell in cells]

            if not cells or not any(cells):
                continue

            if len(cells) == 3:

                name, quantity, mrp = cells
                barcode = None
                brand = None
                package_size = None

            elif len(cells) == 4:

                barcode, name, quantity, mrp = cells
                brand = None
                package_size = None

            else:
                warnings.append(
                    f"{source_name}, row {row_number}: "
                    "expected Item | Qty | MRP."
                )
                continue

            if not name:
                continue

            products.append(
                _make_product(
                    name=name,
                    barcode=barcode,
                    quantity=quantity,
                    mrp=mrp,
                    brand=brand,
                    package_size=package_size,
                    source_name=source_name,
                    source_type=source_type,
                )
            )

    if not products:
        warnings.append(
            f"{source_name}: no product rows found. "
            "Expected Item Name | Quantity | MRP Price."
        )

    return ExtractionResult(
        products=products,
        warnings=warnings,
    )


def parse_product_csv(
    csv_path: str | Path,
    *,
    source_name: str | None = None,
) -> ExtractionResult:

    path = Path(csv_path)
    display_name = source_name or path.name

    if not path.is_file():
        return ExtractionResult(
            warnings=[f"{display_name}: CSV file does not exist."]
        )

    try:

        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = path.read_text(encoding="cp1252")

    except OSError as exc:
        return ExtractionResult(
            warnings=[f"{display_name}: could not read CSV: {exc}"]
        )

    if not text.strip():
        return ExtractionResult(
            warnings=[f"{display_name}: CSV file is empty."]
        )

    delimiter = _choose_delimiter(text)

    return parse_product_text(
        text,
        source_name=display_name,
        source_type="csv_file",
        delimiter=delimiter,
    )


def _merge_product(
    target: ProductDraft,
    incoming: ProductDraft,
    method: str,
) -> None:

    target.match_method = method

    if _normalise(target.name) != _normalise(incoming.name):
        _add_reason(
            target,
            "Matched records contain different product names."
        )

    for source in incoming.source_names:
        if source not in target.source_names:
            target.source_names.append(source)

    for source_type in incoming.source_types:
        if source_type not in target.source_types:
            target.source_types.append(source_type)

    if (
        target.quantity is None
        or incoming.quantity is None
    ):
        target.quantity = None
        _add_reason(
            target,
            "Quantity missing in one matched source; verify the total."
        )
    else:
        target.quantity += incoming.quantity

    prices = sorted(
        set(
            target.mrp_values_paise
            + incoming.mrp_values_paise
        )
    )

    target.mrp_values_paise = prices

    if len(prices) > 1:
        target.mrp_paise = None
        _add_reason(
            target,
            "MRP differs between matched sources; select the correct value."
        )

    elif prices:
        target.mrp_paise = prices[0]

    for reason in incoming.review_reasons:
        _add_reason(target, reason)


import unicodedata


def _duplicate_name_key(value: str | None) -> str | None:
    """
    Normalize product names for duplicate detection.

    Handles:
    - Uppercase/lowercase
    - Extra spaces
    - Punctuation differences
    - Unicode compatibility characters

    Does NOT remove variant words such as Small, Medium,
    Large or Premium.
    """

    if not value:
        return None

    value = unicodedata.normalize("NFKC", value)
    value = value.casefold()

    value = re.sub(
        r"[\W_]+",
        " ",
        value,
        flags=re.UNICODE,
    )

    return re.sub(r"\s+", " ", value).strip() or None


def _duplicate_barcode(value: str | None) -> str | None:

    if not value:
        return None

    return re.sub(r"\s+", "", value.strip()) or None


def _duplicate_metadata_conflicts(
    first: ProductDraft,
    second: ProductDraft,
) -> list[str]:

    conflicts = []

    for field_name, label in (
        ("brand", "brand"),
        ("package_size", "package size"),
    ):

        first_value = _duplicate_name_key(
            getattr(first, field_name)
        )

        second_value = _duplicate_name_key(
            getattr(second, field_name)
        )

        if (
            first_value
            and second_value
            and first_value != second_value
        ):
            conflicts.append(label)

    return conflicts


def _merge_duplicate_product(
    target: ProductDraft,
    incoming: ProductDraft,
    match_method: str,
) -> None:

    target.match_method = match_method

    # Keep the original name rather than silently replacing it.
    if (
        _duplicate_name_key(target.name)
        != _duplicate_name_key(incoming.name)
    ):
        _add_reason(
            target,
            "Same barcode found with different product names. "
            "Verify product identity.",
        )

    # Preserve barcode if the existing record does not have one.
    if not target.barcode and incoming.barcode:
        target.barcode = incoming.barcode

    # Preserve brand and package information.
    for field_name in ("brand", "package_size"):

        existing_value = getattr(target, field_name)
        incoming_value = getattr(incoming, field_name)

        if not existing_value and incoming_value:
            setattr(target, field_name, incoming_value)

        elif (
            existing_value
            and incoming_value
            and _duplicate_name_key(existing_value)
            != _duplicate_name_key(incoming_value)
        ):
            _add_reason(
                target,
                f"Conflicting {field_name.replace('_', ' ')} "
                "found in duplicate records.",
            )

    # Combine source information.
    for source_name in incoming.source_names:

        if source_name not in target.source_names:
            target.source_names.append(source_name)

    for source_type in incoming.source_types:

        if source_type not in target.source_types:
            target.source_types.append(source_type)

    # Add quantities.
    if (
        target.quantity is None
        or incoming.quantity is None
    ):

        target.quantity = None

        _add_reason(
            target,
            "Quantity is missing in one of the duplicate records. "
            "Total quantity requires review.",
        )

    else:
        target.quantity += incoming.quantity

    # Collect all observed prices.
    existing_prices = (
        target.mrp_values_paise
        or (
            [target.mrp_paise]
            if target.mrp_paise is not None
            else []
        )
    )

    incoming_prices = (
        incoming.mrp_values_paise
        or (
            [incoming.mrp_paise]
            if incoming.mrp_paise is not None
            else []
        )
    )

    all_prices = sorted(
        set(existing_prices + incoming_prices)
    )

    target.mrp_values_paise = all_prices

    if len(all_prices) > 1:

        target.mrp_paise = None

        _add_reason(
            target,
            "Different prices found for this product. "
            "Select the correct price during review.",
        )

    elif len(all_prices) == 1:

        target.mrp_paise = all_prices[0]

    else:
        target.mrp_paise = None

    # Preserve other review warnings.
    for reason in incoming.review_reasons:
        _add_reason(target, reason)


def consolidate_products(
    products: Iterable[ProductDraft],
) -> list[ProductDraft]:
    """
    Consolidate duplicate stock records.

    Matching priority:
        1. Exact barcode.
        2. Exact normalized product name.

    Name-based matching is allowed only when known barcodes
    and known brand/package values do not conflict.

    Ambiguous records remain separate for manual review.
    """

    output: list[ProductDraft] = []

    # O(1) barcode lookup.
    barcode_index: dict[str, ProductDraft] = {}

    # A name can map to multiple products if they have
    # different barcodes or conflicting product details.
    name_index: dict[str, list[ProductDraft]] = {}

    for incoming in products:

        incoming_barcode = _duplicate_barcode(
            incoming.barcode
        )

        name_key = _duplicate_name_key(
            incoming.name
        )

        if not name_key:

            _add_reason(
                incoming,
                "Product name is empty. Duplicate matching is impossible.",
            )

            output.append(incoming)
            continue

        same_name_records = name_index.get(
            name_key,
            [],
        )

        # -------------------------------------------------
        # PRIORITY 1: EXACT BARCODE
        # -------------------------------------------------

        matched = (
            barcode_index.get(incoming_barcode)
            if incoming_barcode
            else None
        )

        match_method = (
            "exact_barcode"
            if matched is not None
            else None
        )

        # -------------------------------------------------
        # PRIORITY 2: EXACT NORMALIZED PRODUCT NAME
        # -------------------------------------------------

        if matched is None:

            compatible_candidates = []

            for existing in same_name_records:

                existing_barcode = _duplicate_barcode(
                    existing.barcode
                )

                # Two different known barcodes are different identities.
                if (
                    incoming_barcode
                    and existing_barcode
                    and incoming_barcode != existing_barcode
                ):
                    continue

                # Different known brand/package values prevent merging.
                conflicts = _duplicate_metadata_conflicts(
                    existing,
                    incoming,
                )

                if conflicts:
                    continue

                compatible_candidates.append(existing)

            if len(compatible_candidates) == 1:

                matched = compatible_candidates[0]
                match_method = "exact_normalized_name"

            elif len(compatible_candidates) > 1:

                _add_reason(
                    incoming,
                    "Ambiguous duplicate: multiple existing products "
                    "have this name. Review barcode and product details.",
                )

                for candidate in compatible_candidates:

                    _add_reason(
                        candidate,
                        "Another product has the same name. "
                        "Manual identity review is required.",
                    )

            elif same_name_records:

                _add_reason(
                    incoming,
                    "Same product name exists with conflicting barcode, "
                    "brand or package details. Kept separate.",
                )

                for candidate in same_name_records:

                    _add_reason(
                        candidate,
                        "Another record has the same name but conflicting "
                        "identity details.",
                    )

        # -------------------------------------------------
        # NO MATCH: CREATE SEPARATE PREVIEW ROW
        # -------------------------------------------------

        if matched is None:

            output.append(incoming)

            name_index.setdefault(
                name_key,
                [],
            ).append(incoming)

            if incoming_barcode:

                barcode_index.setdefault(
                    incoming_barcode,
                    incoming,
                )

            continue

        # -------------------------------------------------
        # MATCH FOUND: CONSOLIDATE
        # -------------------------------------------------

        _merge_duplicate_product(
            matched,
            incoming,
            match_method or "unknown",
        )

        # A barcode may have been supplied by a later source
        # for a record that previously had no barcode.
        matched_barcode = _duplicate_barcode(
            matched.barcode
        )

        if matched_barcode:

            barcode_index.setdefault(
                matched_barcode,
                matched,
            )

    return output

def extract_single_source(source: object) -> ExtractionResult:

    source_type = getattr(source, "source_type", None)

    source_name = getattr(
        source,
        "display_name",
        "Unnamed source",
    )

    if source_type == "whatsapp_text":

        return parse_product_text(
            getattr(source, "content", None) or "",
            source_name=source_name,
            source_type="whatsapp_text",
        )

    if source_type in {"csv_file", "csv_upload"}:

        file_path = getattr(source, "file_path", None)

        if not file_path:
            return ExtractionResult(
                warnings=[f"{source_name}: CSV path is missing."]
            )

        return parse_product_csv(
            file_path,
            source_name=source_name,
        )

    return ExtractionResult(
        warnings=[
            f"{source_name}: unsupported source type '{source_type}'. "
            "Only WhatsApp text and CSV uploads are enabled."
        ]
    )