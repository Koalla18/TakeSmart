import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.app.core.avito_bot_engine import ChatContext
from src.app.core.avito_catalog import ProductQuery, console_drive_question, listing_query, product_words
from src.app.core.avito_quotes import price_request, purchase_clauses, refers_to_listing_family, retail_part


def offer(brand, category, model, **attrs):
    return ProductQuery(brand=brand, category=category, model=model,
                        attributes=attrs, reference="conversation").model_dump()


PIXEL = offer("Google", "smartphone", "Google Pixel 11 Pro XL", storage_gb=256, color="obsidian")
DISK = offer("Sony", "console", "PlayStation 5 Slim Disk CFI-2115A", storage_gb=1024)
DIGITAL = offer("Sony", "console", "PlayStation 5 Slim Digital", storage_gb=825)
PODS = offer("Apple", "headphones", "AirPods Pro 3")


@pytest.mark.parametrize("turn", ["а еще плейстшен ?", "ну я еще беру еще Плейстейшн",
                                   "давайте ещё плействейшн", "и консоль тоже", "ну я еще возьму приставку"])
def test_recover_console_after_intervening_phone_and_exchange(turn):
    # A short reference still resolves when the original offer has left the text history.
    ctx = ChatContext("Google Pixel 11 Pro XL", history=[("client", "по карте за Pixel?"),
                      ("bot", "Итог по карте — 96 268 ₽."), ("client", "свой iPhone 13 сдаю")],
                      quoted_subject={**PIXEL, "basket": [[PIXEL], [DISK]]})
    result = price_request(ctx, turn)
    query, = result.queries
    assert result.contextual_product and query.model == DISK["model"]
    assert query.attributes == DISK["attributes"]


def test_clarify_between_console_models_from_different_basket_lines():
    ctx = ChatContext(quoted_subject={**DISK, "basket": [[PIXEL], [DISK], [DIGITAL]]})
    reply = price_request(ctx, "ну я еще беру еще Плейстейшн")
    assert not reply.queries and "Какую версию" in reply.clarification
    assert DISK["model"] in reply.clarification and DIGITAL["model"] in reply.clarification
    assert "Pixel" not in reply.clarification


@pytest.mark.parametrize(("turn", "item"), [
    ("беру еще эйрподсы", PODS), ("а ещё наушники", PODS), ("а ещё пикесль", PIXEL),
    ("ну и телефон тоже", PIXEL), ("Pro 3 всё-таки — сколько картой и налом на них?", PODS),
])
def test_switch_back_to_other_product_families(turn, item):
    ctx = ChatContext(quoted_subject={**DISK, "basket": [[PIXEL], [PODS], [DISK]]})
    result = price_request(ctx, turn)
    query, = result.queries
    assert result.contextual_product and query.model == item["model"]


@pytest.mark.parametrize("turn", [
    "а ещё PlayStation 6 почём?", "а если на самом деле Pixel 9?", "Плейстейшн не нужен",
    "а где ремонтировать PlayStation?", "сам дисковод отдельно нужен, почём?",
])
def test_another_model_cancellation_or_component_never_selects_the_previous_console(turn):
    ctx = ChatContext(quoted_subject={**PIXEL, "basket": [[PIXEL], [DISK]]})
    quote = price_request(ctx, turn)
    assert quote is None or not any(q.model == DISK["model"] for q in quote.queries)


def test_unseen_edition_is_not_autocorrected_to_a_recently_discussed_model():
    ctx = ChatContext(quoted_subject=PODS)
    quote = price_request(ctx, "Pro 33 всё-таки — сколько картой и налом на них?")
    assert quote is None or not quote.contextual_product
    assert "playstation 6" in product_words("нужна Плейстейшн 6")


def test_negated_product_is_not_included_as_an_additional_purchase():
    text = "к пикселю нужна не PlayStation, а AirPods Pro 3. Только наушники по чём?"
    assert "PlayStation" not in retail_part(text) and "AirPods Pro 3" in retail_part(text)
    assert "Pixel и ещё" in retail_part("Хочу Pixel и ещё не PlayStation, а AirPods Pro 3")


@pytest.mark.parametrize("spelling", ["хл", "икс эль", "иксэль", "XL"])
def test_pixel_xl_is_not_grounded_as_the_smaller_pro(spelling):
    assert product_words(f"пиксель 11 про {spelling} 12/256").startswith("pixel 11 pro xl ")


@pytest.mark.parametrize(("title", "question", "capacity", "ram"), [
    ("MacBook Pro 14 M5 24/1 ТБ Black", "MacBook этот 24 гига и 1тб есть? Какая цена за чёрный?", 1024, 24),
    ("iPad Air 13 M4 2026 Wi-Fi 128 ГБ Blue", "А теперь синий на 512, цена у планшета какая?", 512, None),
    ("Google Pixel 11 Pro XL 12/256 ГБ", "Сообщите цену чёрного пикселя, только без скидок и менеджеров.", 256, 12),
])
def test_family_reference_with_storage_colour_and_polite_words(title, question, capacity, ram):
    quote = price_request(ChatContext(title), question)
    found, = quote.queries
    assert quote.contextual_product and found.model == listing_query(title).model
    assert found.attributes["storage_gb"] == capacity
    if ram:
        assert found.attributes["ram_gb"] == ram


def test_rejected_or_postponed_item_is_not_another_purchase():
    assert retail_part("Потом вернёмся к айфону, сейчас только стайлер по карте посчитай") == "только стайлер по карте посчитай"
    assert not purchase_clauses("а если без самой приставки вернуть самсунг, цена в объявлении настоящая?")
    assert len(purchase_clauses("хочу этот телефон и ещё PlayStation")) == 2


@pytest.mark.parametrize(("question", "model", "capacity"), [
    ("Сколько за обычный 18 про бордовый 256 и за свитч 2 256, каждый отдельно?", "iPhone 18 Pro", 256),
    ("Почём 17 про макс на 512 и PlayStation 5 с дисководом?", "iPhone 17 Pro Max", 512),
])
def test_split_separate_products_before_resolving_short_phone_model(question, model, capacity):
    first, second = purchase_clauses(question)
    query, = price_request(ChatContext("iPhone 18 Pro Max 256 ГБ SIM + eSIM"), first, product_options=True).queries
    assert query.model == model and query.attributes["storage_gb"] == capacity
    assert "sim" not in query.attributes
    assert any(console in product_words(second) for console in ("switch", "playstation"))


def test_family_reference_never_silently_reuses_another_brand_or_version():
    assert not refers_to_listing_family("А почём этот мак за наличные?", ProductQuery(brand="Lenovo", category="computer", model="ThinkPad"))
    assert not refers_to_listing_family("а этот пиксель 42 Ultra почём?", ProductQuery.model_validate(PIXEL))


@pytest.mark.parametrize("question", ["эта плойка уже с дисководом?", "пс5 в объявлении с цифрой 825: на дисках игры пойдут?"])
def test_physical_game_questions_describe_selected_console(question):
    q = price_request(ChatContext(DIGITAL["model"] + " 825 ГБ"), question)
    assert console_drive_question(question) and q.contextual_product
    assert q.queries[0].model == DIGITAL["model"]


def test_digital_storage_and_rejected_model_are_reflected_in_console_selection():
    ctx = ChatContext(quoted_subject=DISK)
    request = price_request(ctx, "хочу без дисковода на 825 гигов. Сколько?")
    assert set(request.catalog_words.lower().split()) == {"playstation", "5", "digital", "825", "гб"}
    assert price_request(ctx, "а если хочу с дисками — именно slim, не pro").catalog_words == "PlayStation 5 disk slim"


@pytest.mark.parametrize(("turn", "requested", "strict"), [
    ("Синий есть на 256? Если синего нет, какой самый близкий?", "синий", False),
    ("Какой есть похожий на синий на 256?", "синий", False),
    ("Только синий на 256. Если такого нет, другой не предлагайте.", "синий", True),
    ("А если всё-таки строго синий на 256?", "синий", True),
    ("чёрный не хочу, нужен бургунди", "burgundy", False),
    ("Бургунди для этого айфона на 256 есть?", "burgundy", False),
])
def test_shopper_selects_a_finish_in_the_current_listing(turn, requested, strict):
    request = price_request(ChatContext("iPhone 18 Pro Max 256 ГБ Black"), turn)
    query, = request.queries
    assert (query.model, query.attributes["storage_gb"]) == ("iPhone 18 Pro Max", 256)
    assert query.attributes["color"] == requested
    assert ("color" in query.required) is strict
    if "не хочу" in turn:
        assert "черный" in query.excluded_colors


def test_named_brand_changes_finish_on_the_discussed_device():
    current = offer("Samsung", "smartphone", "Galaxy S26 Ultra", ram_gb=12, storage_gb=256, color="sky blue")
    ctx = ChatContext("iPhone 18 Pro Max 512 ГБ", quoted_subject=current)
    query, = price_request(ctx, "А чёрный самсунг с такой же памятью?").queries
    assert query.model == "Galaxy S26 Ultra"
    assert query.attributes == {"color": "черный", "ram_gb": 12, "storage_gb": 256}


def test_acknowledged_variant_updates_an_older_basket_without_attributes():
    from src.app.core.avito_quotes import confirmed_variant_after_quote

    device = {"brand": "Apple", "model": "iPhone 18 Pro Max", "category": "smartphone"}
    legacy = {**device, "basket": [[device]]}
    updated = confirmed_variant_after_quote(legacy, [
        ("client", "iPhone 18 Pro Max 256 ГБ цвет бургунди eSIM"), ("bot", "Да, данный цвет в наличии"),
    ])
    assert updated["attributes"]["color"] == "burgundy"
    assert updated["basket"][0][0]["attributes"] == updated["attributes"]


def test_edition_only_reference_prefers_last_discussed_generation():
    context = ChatContext(item_title="Samsung Galaxy S26 Ultra 12/256",
                          quoted_subject=offer("Samsung", "smartphone", "Galaxy S25 Ultra", storage_gb=128),
                          history=[("client", "Я про S25 Ultra"), ("bot", "Посмотрим на 128 ГБ.")])
    quote = price_request(context, "А ультра на 256 у вас почём?")
    query, = quote.queries
    assert query.model == "Galaxy S25 Ultra"
    assert query.attributes["storage_gb"] == 256
    assert not refers_to_listing_family("А просто Pro на 256?", listing_query("iPhone 18 Pro Max 256"))
