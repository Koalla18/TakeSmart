import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.app.core.avito_bot_engine import CatalogItem, ChatContext
from src.app.core.avito_catalog import Match, ProductQuery, SearchResult, import_colors, listing_query
from src.app.core.avito_quotes import asked_title, console_drive_answer, names_another_item, price_request, refers_to_listing_family


PIXEL = "Google Pixel 11 Pro XL, 12/256 ГБ, SIM + eSIM"
BLACK = "Google Pixel 11 Pro XL 12/256 ГБ, Obsidian"
DISK = "PlayStation 5 Slim Disk CFI-2115A"
DIGITAL = "PlayStation 5 Slim Digital"
PRO = "PlayStation 5 Pro CFI-7121B"
PRICE = f"{BLACK} — 82 990 ₽\n{DISK} 1 ТБ — 78 990 ₽\n{DIGITAL} 825 ГБ — 76 990 ₽"
PALETTE = import_colors(PRICE)


def mixed_context():
    return ChatContext(PIXEL, history=[
        ("bot", f"{BLACK} — 82 990 ₽ без trade-in\n{DISK} 1 ТБ — 78 990 ₽ без trade-in"),
        ("client", "ну вот этот пиксель черный"),
        ("bot", f"{BLACK} — 82 990 ₽ без trade-in"),
    ])


@pytest.mark.parametrize("turn", ["И по пикселю уточни, сколько наличными выйдет?", "Пиксель по карте сколько?"])
def test_quote_returns_to_previous_phone_and_preserves_configuration(turn):
    ctx = mixed_context()
    ctx.history.append(("bot", f"{DISK} 1 ТБ — 78 990 ₽ без trade-in"))
    quote = price_request(ctx, turn, PALETTE)
    query, = quote.queries
    assert quote.contextual_product and query.model == "Google Pixel 11 Pro XL"
    assert query.attributes == {"storage_gb": 256, "ram_gb": 12, "color": "obsidian", "sim": "physical_esim"}


def test_asking_by_family_after_multiple_generations_needs_a_choice():
    ctx = ChatContext(PIXEL, history=[("bot", f"{BLACK} — 82 990 ₽\nGoogle Pixel 10 Pro 128 ГБ — 55 000 ₽")])
    quote = price_request(ctx, "а по пикселю сколько за нал?", PALETTE)
    assert not quote.queries and "Pixel 10 Pro" in quote.clarification and "Pixel 11 Pro XL" in quote.clarification


@pytest.mark.parametrize("turn", [
    "Есть ли трейд-ин? Хочу оплатить картой, хочу кредит. По чём?",
    "по чем без трейд ина?", "спс, а по чем?", "доброго, почём?", "мерси, цена за наличные?",
])
def test_payment_and_greetings_are_not_model_names(turn):
    assert not names_another_item(asked_title(turn), PALETTE)


def test_mac_references_the_apple_computer_but_not_an_unrelated_listing():
    quote = price_request(ChatContext("MacBook Pro 14 M5"), "мак по чем, а мой айфон 14 128 примете?", PALETTE)
    assert quote.contextual_product and quote.queries[0].model == "MacBook Pro 14 M5"
    assert not refers_to_listing_family("мак по чем", ProductQuery(brand="Huawei", category="computer", model="MateBook"))


@pytest.mark.parametrize("turn", [
    "По Pixel Fold сколько?", "Пиксель 9 почём?", "Сколько стоит чехол для Pixel?",
    "Сколько за Samsung?", "Сколько пикселей на экране?",
])
def test_a_different_model_or_an_accessory_does_not_reuse_the_listed_phone(turn):
    assert not refers_to_listing_family(turn, listing_query(PIXEL, PALETTE))


def test_console_feature_uses_an_earlier_purchase_and_its_exact_model():
    quote = price_request(mixed_context(), "И по плойке вопрос: она с дисководом?", PALETTE)
    query, = quote.queries
    assert quote.contextual_product and query.model == DISK and query.attributes["storage_gb"] == 1024


@pytest.mark.parametrize(("model", "turn", "lead"), [
    (DISK, "И по плойке вопрос: она с дисководом?", "Да, это версия с дисководом."),
    (DISK, "Она без дисковода?", "Нет, это версия с дисководом."),
    (DIGITAL, "У неё есть дисковод?", "Нет, это версия без дисковода."),
    (DIGITAL, "Она без дисковода?", "Да, это версия без дисковода."),
    (DIGITAL, "а она без дисковода или с ним?", "Эта версия идёт без дисковода."),
    (PRO, "она с дисководом?", "В прайсе не указано, входит ли дисковод"),
])
def test_hardware_answers_follow_the_price_row(model, turn, lead):
    query, = price_request(ChatContext(model), turn, PALETTE).queries
    item = CatalogItem(model, "console", 78000, attributes={"catalog_model": model})
    result = SearchResult(query, [Match(item, "exact")], "exact")
    assert query.model == model
    answer = console_drive_answer(turn, [result], "78 000 ₽")
    assert answer.startswith(lead) and "78 000 ₽" in answer


def test_editions_offers_and_drive_accessory_are_different_queries():
    ctx = ChatContext(f"{DIGITAL} 825 ГБ")
    different = price_request(ctx, "А если именно с дисками чтобы?", PALETTE)
    assert different.catalog_words == "PlayStation 5 disk"
    drive, = price_request(ctx, "Мне только сам дисковод отдельно нужен, сколько он стоит?", PALETTE).queries
    assert drive.model == "PlayStation 5 Дисковод" and drive.brand == "Sony"
    assert not price_request(ChatContext(PIXEL), "Она с дисководом?", PALETTE)


def test_current_non_playstation_console_is_not_replaced_by_prior_sony_offer():
    ctx = mixed_context()
    ctx.quoted_subject = ProductQuery(category="console", brand="Microsoft", model="Xbox Series S").model_dump()
    quote = price_request(ctx, "Она с дисководом?", PALETTE)
    assert quote is None or all("PlayStation" not in q.model for q in quote.queries)


def test_customer_naming_products_in_an_unrelated_listing_uses_those_price_rows():
    from src.app.api.routers.avito_bot import test_chat as preview
    from src.app.core import avito_bot_service as bot
    from src.app.database.session import AsyncSessionFactory, engine
    from src.app.schemas.avito_bot import AvitoBotConfig, TestIn

    if (os.environ.get("TAKESMART_CATALOG_INTEGRATION") != "1" or engine.url.database != "takesmart_avito_test"
            or engine.url.host not in ("localhost", "127.0.0.1")):
        pytest.skip("requires isolated PostgreSQL")
    rows = [
        "@|34990|Dyson HS08 Ceramic Pink||Ceramic Pink|розовый||||",
        "@|77990|Mac mini M4 16/512 ГБ|16/512 ГБ|||Индия|||",
        "@|159990|iMac 24 M4 8/8 16/256 ГБ, Blue|16/256 ГБ|Blue|синий|США|||",
        "@|3000|Блок Apple 20w|||||||",
        "@|52000|GoPro Mission 1 Pro|||||||",
        "@|54990|GoPro Mission 1 Pro надорвана коробка или помятая|||||||",
        "@|35990|Samsung Galaxy A57 5G Icy 8/256 ГБ, Blue|8/256 ГБ|Blue|синий||||",
        "@|35990|Samsung Galaxy A57 5G 8/256 ГБ, Lilac|8/256 ГБ|Lilac|сиреневый||||",
    ]

    async def run():
        try:
            async with AsyncSessionFactory.begin() as db:
                await bot.save_config(db, AvitoBotConfig(enabled=True, price_list="\n".join(rows),
                                                        llm_provider="deepseek", llm_api_key="local-unit-test"))
            for question, index in [
                ("не, давай вообще Mac mini M4 на 16/512, за сколько выйдет?", 1),
                ("а аймак M4 на 256 синий есть?", 2),
                ("мне бы блок apple на 20 ватт, почём он?", 3),
                ("вообще хочу GoPro Mission 1 Pro надорвана коробка или помятая, какой ценник?", 5),
                ("Сколько стоит Samsung Galaxy A57 5G Icy 8/256 ГБ, Blue?", 6),
                ("Сколько стоит Кофеварка Q1000?", None),
                ("я думаю про Mac mini M999. Наличными почём?", None),
                ("а камеру GoPrrro Mission 197? если за нал сколько выйдет?", None),
            ]:
                result = await preview(TestIn(item_title="Dyson HS08 Ceramic Pink", text=question))
                assert result.action == "reply" and result.order is None
                shown = [match["source_line"] for search in result.search or []
                         for match in search["matches"] if match.get("shown")]
                if index is None:
                    assert not shown and "₽" not in result.messages[0].text, question
                else:
                    assert shown == [rows[index]], question
        finally:
            await engine.dispose()

    with patch.object(bot, "llm_call", new=AsyncMock(side_effect=AssertionError("SKU should reach the catalog"))):
        asyncio.run(run())
