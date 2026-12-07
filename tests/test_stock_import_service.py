from decimal import Decimal
from types import SimpleNamespace

from desktop.services.stock_import_service import (
    consolidate_products,
    extract_import_sources,
    parse_product_text,
)


def test_parse_pipe_table():
    text = """Barcode | Item | Qty | MRP
8901234567890 | Rice 5 kg | 10 | 250.00
8901234567891 | Soap | 6 | 35
"""

    result = parse_product_text(text)

    assert len(result.products) == 2
    assert result.products[0].barcode == "8901234567890"
    assert result.products[0].quantity == Decimal("10")
    assert result.products[0].mrp_paise == 25000


def test_parse_labeled_whatsapp_text():
    text = (
        "Product: Rice 5 kg, Barcode: 8901234567890, "
        "Qty: 10, MRP: Rs. 250"
    )

    result = parse_product_text(text)

    assert len(result.products) == 1
    assert result.products[0].name == "Rice 5 kg"
    assert result.products[0].barcode == "8901234567890"
    assert result.products[0].quantity == Decimal("10")
    assert result.products[0].mrp_paise == 25000


def test_parse_compact_record():
    result = parse_product_text(
        "Rice 5 kg - Qty: 4 - MRP: 65"
    )

    assert len(result.products) == 1
    assert result.products[0].quantity == Decimal("4")
    assert result.products[0].mrp_paise == 6500


def test_empty_text():
    result = parse_product_text("  ")

    assert result.products == []
    assert result.warnings


def test_same_barcode_merges_quantities():
    a = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "8901234567890 | Rice | 10 | 250",
        source_name="WhatsApp",
    ).products[0]

    b = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "8901234567890 | Rice | 5 | 250",
        source_name="Image OCR",
        source_type="product_list_image",
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 1
    assert result[0].quantity == Decimal("15")
    assert set(result[0].source_names) == {
        "WhatsApp", "Image OCR"
    }


def test_different_mrp_values_are_flagged():
    a = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "8901234567890 | Rice | 10 | 250"
    ).products[0]

    b = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "8901234567890 | Rice | 5 | 260"
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 1
    assert result[0].quantity == Decimal("15")
    assert result[0].mrp_paise is None
    assert result[0].mrp_values_paise == [25000, 26000]
    assert result[0].needs_review


def test_name_brand_package_matching():
    a = parse_product_text(
        "Product: Tea, Brand: ABC, "
        "Package Size: 500 g, Qty: 4, MRP: 120"
    ).products[0]

    b = parse_product_text(
        "Product: Tea, Brand: ABC, "
        "Package Size: 500 g, Qty: 6, MRP: 120"
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 1
    assert result[0].quantity == Decimal("10")
    assert result[0].match_method == "name_brand_package"


def test_name_only_records_are_not_merged():
    a = parse_product_text(
        "Product: Tea, Qty: 4, MRP: 120"
    ).products[0]

    b = parse_product_text(
        "Product: Tea, Qty: 6, MRP: 120"
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 2
    assert all(item.needs_review for item in result)


def test_different_barcodes_are_not_merged():
    a = parse_product_text(
        "Product: Tea, Barcode: 111, Brand: ABC, "
        "Package Size: 500 g, Qty: 4, MRP: 120"
    ).products[0]

    b = parse_product_text(
        "Product: Tea, Barcode: 222, Brand: ABC, "
        "Package Size: 500 g, Qty: 6, MRP: 120"
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 2


def test_whatsapp_source_is_extracted():
    sources = [
        SimpleNamespace(
            source_type="whatsapp_text",
            display_name="WhatsApp",
            content=(
                "Barcode | Item | Qty | MRP\n"
                "12345 | Milk | 3 | 30"
            ),
            file_path=None,
        )
    ]

    result = extract_import_sources(sources)

    assert len(result.products) == 1
    assert result.products[0].name == "Milk"


def test_missing_image_path_is_reported():
    sources = [
        SimpleNamespace(
            source_type="product_list_image",
            display_name="missing.jpg",
            content=None,
            file_path="does-not-exist.jpg",
        )
    ]

    result = extract_import_sources(sources)

    assert result.products == []
    assert any(
        "does not exist" in warning.lower()
        for warning in result.warnings
    )