import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.app.core.avito_basket import wants_item_changes
from src.app.core.avito_bot_engine import ChatContext
from src.app.core.avito_catalog import (
    ProductQuery,
    color_candidates,
    listing_query,
    model_identity_matches,
    model_key,
    models_in_text,
    prepare,
)
from src.app.core.avito_quotes import asked_title, price_request, query_from_words


def lookup(text, *entries):
    rows = [SimpleNamespace(id=i, brand_key=brand, category_key=category, name=name,
                            key=model_key(name, brand), min_price=10_000)
            for i, (brand, category, name) in enumerate(entries, 1)]
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows)))
    return {query.model for query in asyncio.run(models_in_text(db, 41, text))}


@pytest.mark.parametrize("text, rows, expected", [
    ("а Samsung Ultra S26 в чёрном на 512", (
        ("samsung", "smartphone", "Samsung Galaxy S26"),
        ("samsung", "smartphone", "Samsung Galaxy S26 Ultra"),
        ("samsung", "smartphone", "Samsung Galaxy S25 Ultra"),
    ), {"Samsung Galaxy S26 Ultra"}),
    ("за Google Pixel XL Pro 11 на 256 сколько?", (
        ("google", "smartphone", "Google Pixel 11 Pro"),
        ("google", "smartphone", "Google Pixel 11 Pro XL"),
    ), {"Google Pixel 11 Pro XL"}),
    ("Framework Laptop AMD 7840U 13 хочу, сколько?", (
        ("framework", "computer", "Framework Laptop 13 AMD 7840U"),
        ("framework", "computer", "Framework Laptop 13 AMD 7640U"),
    ), {"Framework Laptop 13 AMD 7840U"}),
    ("Ищу MacBook эйр m4 на 512, какой есть экран?", (
        ("apple", "computer", "MacBook Air 13 M4"),
        ("apple", "computer", "MacBook Air 15 M4"),
        ("apple", "computer", "MacBook Pro 14 M4"),
        ("apple", "computer", "MacBook Air 13 M5"),
    ), {"MacBook Air 13 M4", "MacBook Air 15 M4"}),
    ("MacBook Эйр M5 16/512 нужен", (
        ("apple", "computer", "MacBook Air 15 M4"),
        ("apple", "computer", "MacBook Pro 14 M5"),
    ), set()),
    ("MacBook Air 15 M6 сколько стоит?", (
        ("apple", "computer", "MacBook Air 15"),
        ("apple", "computer", "MacBook Air 15 M5"),
    ), set()),
    ("Нужен Galaxy S26 Ultra на 256", (
        ("samsung", "smartphone", "Samsung Galaxy S26"),
        ("samsung", "smartphone", "Samsung Galaxy S25 Ultra"),
    ), set()),
])
def test_current_import_grounds_reordered_and_incomplete_names(text, rows, expected):
    assert lookup(text, *rows) == expected


@pytest.mark.parametrize("proposed, catalog_name, matches", [
    ({"model": "Samsung Ultra S26", "brand": "Samsung"}, "Galaxy S26 Ultra", True),
    ({"model": "Samsung Galaxy S25 Ultra"}, "Galaxy S26 Ultra", False),
    ({"model": "Galaxy S26"}, "Galaxy S26 Ultra", False),
    ({"model": "Galaxy S26 Ultra", "brand": "Sony"}, "Galaxy S26 Ultra", False),
    ({"model": "Galaxy S26 Ultra", "category": "tablet"}, "Galaxy S26 Ultra", False),
    ({}, "Galaxy S26 Ultra", False),
])
def test_planner_references_must_preserve_catalog_identity(proposed, catalog_name, matches):
    actual = ProductQuery(model=catalog_name, brand="Samsung", category="smartphone")
    assert model_identity_matches(ProductQuery(**proposed), actual) is matches


def test_hardware_year_can_be_omitted_but_not_replaced():
    actual = ProductQuery(model="iPad Air 13 M4 2026 Wi-Fi", brand="Apple", category="tablet")
    assert model_identity_matches(ProductQuery(model="iPad Air 13 M4 Wi-Fi"), actual)
    assert not model_identity_matches(ProductQuery(model="iPad Air 13 M4 2025 Wi-Fi"), actual)
    assert not model_identity_matches(ProductQuery(model="iPad Air 13 M4 Cellular"), actual)


def test_buyer_can_compare_screen_sizes_and_reject_only_a_radio_option():
    current = listing_query("iPad Air 13 M4 2026 Cell 256 ГБ Blue")
    ctx = ChatContext(item_title="Google Pixel 11 Pro XL", quoted_subject=current.model_dump())
    text = "Сравните только 11 и 13 вайфай на 256, сотовый не беру. Сколько каждый?"

    assert not wants_item_changes(text, [[current]])
    request = price_request(ctx, text)
    assert {model_key(q.model) for q in request.queries} == {model_key(f"iPad Air {size} M4 2026 Wi-Fi") for size in (11, 13)}
    assert all(q.attributes == {"storage_gb": 256, "color": "blue"} for q in request.queries)


def test_changes_watch_case_without_switching_edition_or_radios():
    current = listing_query("Apple Watch Series 11 42 мм GPS Silver")
    ctx = ChatContext(item_title="iPhone 17 Pro", quoted_subject=current.model_dump())
    request = price_request(ctx, "Нужны побольше, 46 и серебристые. Почём они?")

    query, = request.queries
    assert model_key(query.model, "apple") == "watch series 11 46 мм gps"
    assert "silver" in color_candidates(query.attributes["color"])


def test_changes_only_named_notebook_memory_and_keeps_other_options():
    current = listing_query("MacBook Air 15 M5 24/1ТБ Silver")
    both = query_from_words(current, "оперативки 24 и ссд 512")
    assert both.attributes == {"ram_gb": 24, "storage_gb": 512}

    ctx = ChatContext(item_title="MacBook Air 15 M5 16/512 Blue", quoted_subject=current.model_dump())
    request = price_request(ctx, "Не поменяйте ничего кроме накопителя, верните 512 и скажите сумму по карте.")

    query, = request.queries
    assert query.model == current.model
    assert query.attributes == {"ram_gb": 24, "storage_gb": 512, "color": "silver"}
    assert request.payment == "card"


@pytest.mark.parametrize("text", [
    "Сколько стоит Google Pixel 11 Pro XL 12/256 Obsidian без trade-in?",
    "Хочу Google Pixel 11 Pro XL 12/256 Obsidian без трейд‑ина, какая цена?",
])
def test_pricing_conditions_do_not_change_catalog_model_identity(text):
    assert asked_title(text) == "Google Pixel 11 Pro XL 12/256 Obsidian"


def test_import_classifies_the_controller_separately_from_the_console():
    rows, errors = prepare("Sony DualSense White — 6 900 ₽\nPlayStation 5 Slim Digital — 44 990 ₽")

    assert not errors
    assert {row["model_key"][:2] for row in rows} == {("sony", "accessory"), ("sony", "console")}
