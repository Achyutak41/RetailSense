from decimal import Decimal
from types import SimpleNamespace

from desktop.services.stock_import_service import (
    consolidate_products,
    extract_import_sources,
    parse_product_csv,
    parse_product_text,
)
from desktop.services.stock_import_service import (
    ProductDraft,
    consolidate_products,
    extract_import_sources,
    parse_product_text,
)


SAMPLE_ROWS = """Tomato Ketchup Medium | 465 | 888.40
Moong Dal Small | 410 | 3663.27
Frying Pan Large | 404 | 4728.02
Floor Cleaner Premium | 393 | 3160.57
Umbrella Premium | 8 | 3830.11
Noodles Premium | 78 | 2583.58
Toothbrush Large | 393 | 4576.65
Ball Pen | 208 | 4341.85
Floor Cleaner Medium | 101 | 892.09
Tomato Ketchup Small | 237 | 1798.80
"""


def test_parse_three_column_whatsapp_sample():
    result = parse_product_text(SAMPLE_ROWS)

    assert len(result.products) == 10

    first = result.products[0]

    assert first.name == "Tomato Ketchup Medium"
    assert first.quantity == Decimal("465")
    assert first.mrp_paise == 88840


def test_parse_price_with_rupee_prefix():
    result = parse_product_text(
        "Sugar | 12 | ₹ 1,234.50"
    )

    assert len(result.products) == 1
    assert result.products[0].mrp_paise == 123450


def test_parse_three_column_comma_whatsapp():
    result = parse_product_text(
        "Rice, 25, 890.75"
    )

    assert len(result.products) == 1
    assert result.products[0].name == "Rice"
    assert result.products[0].quantity == Decimal("25")
    assert result.products[0].mrp_paise == 89075


def test_parse_headered_csv_text():
    text = (
        "Item,Qty,MRP Price\n"
        "Rice 5 kg,4,250.00\n"
        "Soap,6,35.50\n"
    )

    result = parse_product_text(
        text,
        source_type="csv_file",
    )

    assert len(result.products) == 2
    assert result.products[1].mrp_paise == 3550


def test_parse_headered_csv_with_barcode():
    text = (
        "Barcode,Item,Quantity,MRP\n"
        "8901234567890,Rice,10,250.00\n"
    )

    result = parse_product_text(
        text,
        source_type="csv_file",
    )

    assert len(result.products) == 1
    assert result.products[0].barcode == "8901234567890"


def test_parse_csv_file_without_headers(tmp_path):
    path = tmp_path / "products.csv"

    path.write_text(
        "Rice,10,250.00\nSoap,5,35.00\n",
        encoding="utf-8",
    )

    result = parse_product_csv(path)

    assert len(result.products) == 2
    assert result.products[0].name == "Rice"
    assert result.products[0].mrp_paise == 25000


def test_parse_csv_file_with_headers(tmp_path):
    path = tmp_path / "products.csv"

    path.write_text(
        "Item Name,Qty,MRP Price\nMilk,3,30.00\n",
        encoding="utf-8",
    )

    result = parse_product_csv(path)

    assert len(result.products) == 1
    assert result.products[0].quantity == Decimal("3")


def test_csv_file_missing_is_reported(tmp_path):
    result = parse_product_csv(
        tmp_path / "missing.csv"
    )

    assert not result.products
    assert "does not exist" in result.warnings[0]


def test_empty_input_is_reported():
    result = parse_product_text("  ")

    assert result.products == []
    assert result.warnings


def test_exact_barcode_duplicate_combines_quantity():
    a = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "1234567890123 | Rice | 10 | 250"
    ).products[0]

    b = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "1234567890123 | Rice | 5 | 250"
    ).products[0]

    combined = consolidate_products([a, b])

    assert len(combined) == 1
    assert combined[0].quantity == Decimal("15")


def test_same_name_without_identity_is_not_merged():
    a = parse_product_text(
        "Rice | 10 | 250"
    ).products[0]

    b = parse_product_text(
        "Rice | 5 | 250"
    ).products[0]

    combined = consolidate_products([a, b])

    assert len(combined) == 2

    assert all(
        any(
            "Possible duplicate" in reason
            for reason in product.review_reasons
        )
        for product in combined
    )


def test_different_mrp_on_exact_barcode_is_flagged():
    a = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "1234567890123 | Rice | 10 | 250"
    ).products[0]

    b = parse_product_text(
        "Barcode | Item | Qty | MRP\n"
        "1234567890123 | Rice | 5 | 260"
    ).products[0]

    combined = consolidate_products([a, b])

    assert len(combined) == 1
    assert combined[0].quantity == Decimal("15")
    assert combined[0].mrp_paise is None
    assert len(combined[0].mrp_values_paise) == 2


def test_import_sources_combines_whatsapp_and_csv(tmp_path):
    path = tmp_path / "products.csv"

    path.write_text(
        "Soap,2,35\n",
        encoding="utf-8",
    )

    sources = [
        SimpleNamespace(
            source_type="whatsapp_text",
            display_name="WhatsApp 1",
            content="Rice | 3 | 250",
            file_path=None,
        ),
        SimpleNamespace(
            source_type="csv_file",
            display_name="stock.csv",
            content=None,
            file_path=str(path),
        ),
    ]

    result = extract_import_sources(sources)

    assert [p.name for p in result.products] == [
        "Rice",
        "Soap",
    ]


def test_duplicate_names_with_variant_names_are_separate():
    result = parse_product_text(
        "Tomato Ketchup Medium | 465 | 888.40\n"
        "Tomato Ketchup Small | 237 | 1798.80"
    )

    assert len(result.products) == 2
    assert result.products[0].name != result.products[1].name


def test_exact_product_name_merges_without_barcode():

    a = parse_product_text(
        "Tomato Ketchup Medium | 465 | 888.40"
    ).products[0]

    b = parse_product_text(
        "Tomato Ketchup Medium | 58 | 888.40"
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 1
    assert result[0].quantity == Decimal("523")
    assert result[0].mrp_paise == 88840
    assert result[0].match_method == "exact_normalized_name"


def test_name_case_spaces_and_punctuation_are_normalized():

    a = parse_product_text(
        "Tomato Ketchup Medium | 10 | 100"
    ).products[0]

    b = parse_product_text(
        " tomato-ketchup   MEDIUM | 5 | 100"
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 1
    assert result[0].quantity == Decimal("15")


def test_product_variants_are_not_merged():

    products = parse_product_text(
        "Tomato Ketchup Small | 10 | 100\n"
        "Tomato Ketchup Medium | 20 | 200\n"
        "Tomato Ketchup Large | 30 | 300\n"
        "Tomato Ketchup Premium | 40 | 400"
    ).products

    result = consolidate_products(products)

    assert len(result) == 4


def test_same_name_different_barcodes_are_not_merged():

    a = ProductDraft(
        name="Rice",
        barcode="111111",
        quantity=Decimal("10"),
        mrp_paise=25000,
        mrp_values_paise=[25000],
    )

    b = ProductDraft(
        name="Rice",
        barcode="222222",
        quantity=Decimal("5"),
        mrp_paise=25000,
        mrp_values_paise=[25000],
    )

    result = consolidate_products([a, b])

    assert len(result) == 2


def test_same_name_different_brands_are_not_merged():

    a = ProductDraft(
        name="Milk",
        brand="Brand A",
        quantity=Decimal("10"),
        mrp_paise=3000,
        mrp_values_paise=[3000],
    )

    b = ProductDraft(
        name="Milk",
        brand="Brand B",
        quantity=Decimal("5"),
        mrp_paise=3000,
        mrp_values_paise=[3000],
    )

    result = consolidate_products([a, b])

    assert len(result) == 2


def test_duplicate_quantity_merges_but_price_conflict_is_flagged():

    a = parse_product_text(
        "Noodles Premium | 78 | 2583.58"
    ).products[0]

    b = parse_product_text(
        "Noodles Premium | 142 | 2273.79"
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 1
    assert result[0].quantity == Decimal("220")
    assert result[0].mrp_paise is None
    assert len(result[0].mrp_values_paise) == 2
    assert result[0].needs_review


def test_duplicate_source_information_is_preserved():

    a = parse_product_text(
        "Rice | 10 | 250",
        source_name="WhatsApp",
    ).products[0]

    b = parse_product_text(
        "Rice | 5 | 250",
        source_name="Stock.csv",
        source_type="csv_file",
    ).products[0]

    result = consolidate_products([a, b])

    assert len(result) == 1
    assert set(result[0].source_names) == {
        "WhatsApp",
        "Stock.csv",
    }


def test_large_duplicate_consolidation():

    products = [
        ProductDraft(
            name="Rice",
            quantity=Decimal("1"),
            mrp_paise=25000,
            mrp_values_paise=[25000],
        )
        for _ in range(50000)
    ]

    result = consolidate_products(products)

    assert len(result) == 1
    assert result[0].quantity == Decimal("50000")
    assert result[0].mrp_paise == 25000