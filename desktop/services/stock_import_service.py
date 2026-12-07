from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable


class StockImportError(Exception):
    """Base error for stock-import extraction."""


class OCRDependencyError(StockImportError):
    """Pillow, pytesseract, or the Tesseract executable is unavailable."""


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
        "barcode", "item code", "itemcode", "product code",
        "code", "ean", "upc", "gtin"
    },
    "name": {
        "item", "item name", "product", "product name",
        "name", "description"
    },
    "quantity": {
        "qty", "quantity", "qnty", "units", "pieces", "pcs"
    },
    "mrp": {"mrp", "mrp price", "retail price"},
    "brand": {"brand", "manufacturer"},
    "package_size": {
        "package size", "pack size", "size",
        "net quantity", "weight", "volume"
    },
}

FIELD_LABELS = {
    "barcode": r"barcode|item\s*code|product\s*code|ean|upc|gtin",
    "name": r"product\s*name|product|item\s*name|item|name",
    "quantity": r"quantity|qty|qnty|units|pieces|pcs",
    "mrp": r"mrp(?:\s*price)?|m\.r\.p\.?",
    "brand": r"brand|manufacturer",
    "package_size": (
        r"package\s*size|pack\s*size|size|net\s*quantity|weight|volume"
    ),
}


def _clean_header(value: str) -> str:
    value = re.sub(r"[_\-]+", " ", value.strip().lower())
    value = re.sub(r"[^a-z0-9 ]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _quantity(value: str | None) -> Decimal | None:
    if not value:
        return None

    match = re.search(r"\d+(?:,\d{3})*(?:\.\d+)?", value)

    if not match:
        return None

    try:
        result = Decimal(match.group().replace(",", ""))
        return result if result > 0 else None
    except InvalidOperation:
        return None


def _mrp_paise(value: str | None) -> int | None:
    if not value:
        return None

    match = re.search(
        r"\d+(?:\.\d{1,2})?",
        value.replace(",", "")
    )

    if not match:
        return None

    try:
        amount = Decimal(match.group())
        if amount < 0:
            return None

        return int((amount * 100).quantize(Decimal("1")))

    except InvalidOperation:
        return None


def _normalise(value: str | None) -> str | None:
    if not value:
        return None

    result = re.sub(r"[^a-z0-9]+", " ", value.casefold())
    return re.sub(r"\s+", " ", result).strip() or None


def _barcode(value: str | None) -> str | None:
    if not value:
        return None

    return re.sub(r"\s+", "", value.strip())


def _add_reason(product: ProductDraft, reason: str) -> None:
    if reason not in product.review_reasons:
        product.review_reasons.append(reason)


def _label_value(line: str, label: str) -> str | None:
    labels = "|".join(
        f"(?:{pattern})"
        for pattern in FIELD_LABELS.values()
    )

    separator = r"(?:[|,;\t]|\s+-\s+)"

    pattern = re.compile(
        rf"(?:^|{separator})\s*(?:{label})\s*[:=]\s*"
        rf"(.*?)\s*(?=(?:{separator})\s*(?:{labels})\s*[:=]|$)",
        re.IGNORECASE,
    )

    match = pattern.search(line)

    return (
        match.group(1).strip(" \t|,;")
        if match
        else None
    )


def _make_draft(
    name: str,
    barcode: str | None,
    quantity: str | None,
    mrp: str | None,
    brand: str | None,
    package_size: str | None,
    source_name: str,
    source_type: str,
) -> ProductDraft:

    price = _mrp_paise(mrp)

    product = ProductDraft(
        name=name.strip(),
        barcode=_barcode(barcode),
        quantity=_quantity(quantity),
        mrp_paise=price,
        brand=(
            brand.strip()
            if brand and brand.strip()
            else None
        ),
        package_size=(
            package_size.strip()
            if package_size and package_size.strip()
            else None
        ),
        source_names=[source_name],
        source_types=[source_type],
        mrp_values_paise=(
            [price] if price is not None else []
        ),
    )

    if not product.barcode:
        _add_reason(
            product,
            "Barcode was not detected."
        )

    if product.quantity is None:
        _add_reason(
            product,
            "Quantity is missing or could not be read."
        )

    if price is None:
        _add_reason(
            product,
            "MRP is missing or could not be read."
        )

    return product


def _detect_header(lines: list[str]):
    for line_no, line in enumerate(lines):

        for delimiter in ("|", "\t", ",", ";"):

            try:
                cells = next(
                    csv.reader([line], delimiter=delimiter)
                )
            except (csv.Error, StopIteration):
                continue

            mapping = {}

            for index, cell in enumerate(cells):
                header = _clean_header(cell)

                for field_name, aliases in HEADER_ALIASES.items():
                    if header in aliases:
                        mapping[field_name] = index
                        break

            if "name" in mapping and "quantity" in mapping:
                return line_no, delimiter, mapping

    return None


def parse_product_text(
    text: str,
    *,
    source_name: str = "WhatsApp text",
    source_type: str = "whatsapp_text",
) -> ExtractionResult:
    """
    Parse headed CSV/TSV/pipe tables or labelled records,
    one product record per line.
    """

    if not isinstance(text, str) or not text.strip():
        return ExtractionResult(
            warnings=[f"{source_name}: input is empty."]
        )

    lines = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .splitlines()
    )

    header = _detect_header(lines)
    result = ExtractionResult()

    # Format 1: a table with a recognised header.
    if header:

        header_line, delimiter, mapping = header

        for row_number, line in enumerate(
            lines[header_line + 1:],
            start=header_line + 2
        ):

            if not line.strip():
                continue

            try:
                cells = next(
                    csv.reader([line], delimiter=delimiter)
                )
            except csv.Error:
                result.warnings.append(
                    f"Line {row_number}: could not read row."
                )
                continue

            def get(field_name: str) -> str | None:
                index = mapping.get(field_name)

                if index is None or index >= len(cells):
                    return None

                return cells[index].strip() or None

            name = get("name")

            if not name:
                result.warnings.append(
                    f"Line {row_number}: product name missing; row skipped."
                )
                continue

            result.products.append(
                _make_draft(
                    name,
                    get("barcode"),
                    get("quantity"),
                    get("mrp"),
                    get("brand"),
                    get("package_size"),
                    source_name,
                    source_type,
                )
            )

    # Format 2: labelled WhatsApp records.
    else:

        for row_number, raw in enumerate(lines, start=1):

            line = raw.strip()

            if not line:
                continue

            values = {
                field_name: _label_value(line, label)
                for field_name, label in FIELD_LABELS.items()
            }

            name = values["name"]

            # Also accept:
            # Rice 5 kg - Qty: 4 - MRP: 65
            if (
                not name
                and values["quantity"]
                and values["mrp"]
            ):

                first = re.search(
                    r"(?:quantity|qty|qnty|units|pieces|pcs|"
                    r"mrp(?:\s*price)?|m\.r\.p\.?)\s*[:=]",
                    line,
                    re.IGNORECASE,
                )

                if first:
                    name = line[:first.start()].strip(
                        " -|,;\t"
                    )

            if not name:
                result.warnings.append(
                    f"{source_name}, line {row_number}: "
                    "product name not recognised; line skipped."
                )
                continue

            result.products.append(
                _make_draft(
                    name,
                    values["barcode"],
                    values["quantity"],
                    values["mrp"],
                    values["brand"],
                    values["package_size"],
                    source_name,
                    source_type,
                )
            )

    if not result.products:
        result.warnings.append(
            f"{source_name}: no product rows recognised. "
            "Use a headed table (Item, Qty, MRP) or labelled "
            "fields (Product: ..., Qty: ..., MRP: ...)."
        )

    return result


def extract_text_from_image(
    image_path: str | Path,
    *,
    tesseract_cmd: str | None = None,
) -> str:
    """
    OCR a product-list image.

    Tesseract must also be installed on Windows.
    """

    path = Path(image_path)

    if not path.is_file():
        raise StockImportError(
            f"Image file does not exist: {path}"
        )

    try:
        from PIL import Image, ImageEnhance, ImageOps
        import pytesseract

    except ImportError as exc:
        raise OCRDependencyError(
            "Install the Pillow and pytesseract Python packages "
            "to use image OCR."
        ) from exc

    executable = (
        tesseract_cmd
        or os.environ.get("TESSERACT_CMD")
    )

    if executable:
        pytesseract.pytesseract.tesseract_cmd = executable

    try:

        with Image.open(path) as original:

            image = ImageOps.grayscale(original)

            longest = max(image.size)

            if longest < 1600:
                scale = 1600 / longest

                image = image.resize(
                    (
                        int(image.width * scale),
                        int(image.height * scale),
                    ),
                    Image.Resampling.LANCZOS,
                )

            image = ImageEnhance.Contrast(image).enhance(1.6)

            text = pytesseract.image_to_string(
                image,
                config="--oem 3 --psm 6",
            )

    except pytesseract.pytesseract.TesseractNotFoundError as exc:
        raise OCRDependencyError(
            "Tesseract executable not found. Install Tesseract "
            "for Windows and set TESSERACT_CMD to the full path "
            "of tesseract.exe."
        ) from exc

    except Exception as exc:
        raise StockImportError(
            f"Could not read image '{path.name}': {exc}"
        ) from exc

    if not text.strip():
        raise StockImportError(
            f"No readable text found in '{path.name}'. "
            "Try a clearer image."
        )

    return text


def _identity(
    product: ProductDraft,
) -> tuple[str, str, str] | None:

    values = tuple(
        _normalise(value)
        for value in (
            product.name,
            product.brand,
            product.package_size,
        )
    )

    return values if all(values) else None


def _merge(
    target: ProductDraft,
    incoming: ProductDraft,
    method: str,
) -> None:

    target.match_method = method

    for value in incoming.source_names:
        if value not in target.source_names:
            target.source_names.append(value)

    for value in incoming.source_types:
        if value not in target.source_types:
            target.source_types.append(value)

    if (
        target.quantity is None
        or incoming.quantity is None
    ):
        target.quantity = None

        _add_reason(
            target,
            "Quantity is missing in at least one matched source."
        )

    else:
        target.quantity += incoming.quantity

    if (
        target.barcode
        and incoming.barcode
        and target.barcode != incoming.barcode
    ):
        _add_reason(
            target,
            "Matched records contain different barcodes."
        )

    elif not target.barcode:
        target.barcode = incoming.barcode

    if _normalise(target.name) != _normalise(incoming.name):
        _add_reason(
            target,
            "Matched records contain different product names; verify identity."
        )

    for attr, label in (
        ("brand", "brand"),
        ("package_size", "package size"),
    ):

        current = getattr(target, attr)
        new_value = getattr(incoming, attr)

        if (
            current
            and new_value
            and _normalise(current) != _normalise(new_value)
        ):
            _add_reason(
                target,
                f"Matched records contain conflicting {label} values."
            )

        elif not current and new_value:
            setattr(target, attr, new_value)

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
            "MRP differs between sources; select the correct value."
        )

    elif prices:
        target.mrp_paise = prices[0]

    for reason in incoming.review_reasons:
        _add_reason(target, reason)


def consolidate_products(
    products: Iterable[ProductDraft],
) -> list[ProductDraft]:
    """
    Merge exact barcodes, or complete name + brand + package matches only.
    """

    output: list[ProductDraft] = []

    for incoming in products:

        incoming_code = _barcode(incoming.barcode)
        found = None
        method = None

        # First priority: exact barcode.
        if incoming_code:

            for existing in output:

                if _barcode(existing.barcode) == incoming_code:
                    found = existing
                    method = "exact_barcode"
                    break

        # Second priority: name + brand + package size.
        if found is None:

            key = _identity(incoming)

            if key:

                for existing in output:

                    if _identity(existing) != key:
                        continue

                    old_code = _barcode(existing.barcode)

                    # Different known barcodes must not be merged.
                    if (
                        incoming_code
                        and old_code
                        and incoming_code != old_code
                    ):
                        continue

                    found = existing
                    method = "name_brand_package"
                    break

        if found is None:

            if (
                not incoming_code
                and _identity(incoming) is None
            ):
                _add_reason(
                    incoming,
                    "Cannot safely auto-match without a barcode "
                    "or complete name, brand and package size.",
                )

            output.append(incoming)

        else:
            _merge(found, incoming, method or "unknown")

    return output


def extract_import_sources(
    sources: Iterable[object],
) -> ExtractionResult:
    """
    Extract WhatsApp and product-list images.
    Report GST invoice and voice sources as pending.
    """

    products: list[ProductDraft] = []
    warnings: list[str] = []

    for source in sources:

        kind = getattr(source, "source_type", None)

        display_name = getattr(
            source,
            "display_name",
            "Unnamed source",
        )

        if kind == "whatsapp_text":

            parsed = parse_product_text(
                getattr(source, "content", None) or "",
                source_name=display_name,
                source_type=kind,
            )

            products.extend(parsed.products)
            warnings.extend(parsed.warnings)

        elif kind == "product_list_image":

            path = getattr(source, "file_path", None)

            if not path:
                warnings.append(
                    f"{display_name}: image path is missing."
                )
                continue

            try:

                ocr_text = extract_text_from_image(path)

                parsed = parse_product_text(
                    ocr_text,
                    source_name=display_name,
                    source_type=kind,
                )

                products.extend(parsed.products)
                warnings.extend(parsed.warnings)

            except StockImportError as exc:
                warnings.append(str(exc))

        elif kind in {
            "gst_invoice",
            "voice_recording",
        }:

            warnings.append(
                f"{display_name}: "
                f"{kind.replace('_', ' ')} extraction "
                "is pending a later checkpoint."
            )

        else:
            warnings.append(
                f"{display_name}: unsupported source type '{kind}'."
            )

    return ExtractionResult(
        products=consolidate_products(products),
        warnings=warnings,
    )