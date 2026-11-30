import pytest

from src.app.core.avito_bot_engine import CatalogItem, ChatContext
from src.app.core.avito_catalog import Match, SearchResult
from src.app.core.avito_quotes import confirm_price, price_request


def context(model, category, **attrs):
    return ChatContext("iPhone SE", quoted_subject={
        "brand": "Apple", "category": category, "model": model,
        "attributes": attrs, "reference": "conversation",
    })


@pytest.mark.parametrize(("phrase", "size"), [
    ("А этот же вдвое больше памяти, цвет оставляем. Сколько будет?", 256),
    ("С той же расцветкой, но памяти в два раза больше?", 256),
    ("В 2 раза меньше памяти", 64),
])
def test_storage_scale_preserves_the_quoted_variant(phrase, size):
    ctx = context("iPad Air 13 M4 2026 Wi-Fi", "tablet", storage_gb=128, color="blue", ram_gb=12)
    query, = price_request(ctx, phrase).queries
    assert query.model == ctx.quoted_subject["model"]
    assert query.attributes == {"color": "blue", "storage_gb": size, "ram_gb": 12}


def test_final_cash_question_with_attributes_confirms_the_last_catalog_price():
    ctx = context("iPad Air 13 M4 2026 Wi-Fi", "tablet", storage_gb=256, color="blue")
    shown = "iPad Air 13 M4 2026 Wi-Fi 256 ГБ, синий (Blue) — 97 990 ₽ без trade-in"
    ctx.history = [("bot", shown)]
    pending = "То есть за синий на 256 окончательная наличкой?"
    request = price_request(ctx, pending)
    assert request.confirmation
    query, = request.queries
    item = CatalogItem("iPad Air 13 M4 2026 Wi-Fi 256 ГБ, Blue", "tablet", 97990, key="blue-256")
    search = [SearchResult(query, [Match(item, "exact")], "exact", 1)]
    assert confirm_price(ctx, pending, search, shown, trade_in_listing=False, card_markup=None).startswith("Да, 97 990 ₽")


@pytest.mark.parametrize(("phrase", "attrs"), [
    ("Вдвое больше оперативки", {"ram_gb": 48, "storage_gb": 1024}),
    ("SSD в два раза меньше?", {"ram_gb": 24, "storage_gb": 512}),
])
def test_named_memory_dimension_on_laptops(phrase, attrs):
    ctx = context("MacBook Pro 14 M5", "computer", ram_gb=24, storage_gb=1024)
    query, = price_request(ctx, phrase).queries
    assert query.attributes == attrs


def test_unknown_base_and_ambiguous_laptop_memory_get_specific_questions():
    mac = context("MacBook Pro 14 M5", "computer", ram_gb=24, storage_gb=1024)
    pending = "А если памяти вдвое больше?"
    request = price_request(mac, pending)
    assert not request.queries and "оперативную память или объём накопителя" in request.clarification
    mac.history = [("client", pending), ("bot", request.clarification), ("client", "Только оперативку")]
    query, = price_request(mac, "Только оперативку").queries
    assert query.attributes == {"ram_gb": 48, "storage_gb": 1024}
    ipad = context("iPad Air 13", "tablet", color="blue")
    request = price_request(ipad, "А этот же вдвое больше памяти?")
    assert not request.queries and "объём накопителя" in request.clarification


@pytest.mark.parametrize("phrase", [
    "А он вдвое дороже? Сколько наличными?",
    "У моего вдвое больше памяти. А этот сколько стоит?",
    "Он вдвое больше памяти имеет, чем мой? И почем он?",
    "Не вдвое больше памяти. Сколько будет за этот?",
])
def test_unrelated_comparisons_do_not_change_the_selected_storage(phrase):
    ctx = context("iPad Air 13 M4", "tablet", storage_gb=128)
    request = price_request(ctx, phrase)
    assert not request or all(q.attributes.get("storage_gb") != 256 for q in request.queries)
