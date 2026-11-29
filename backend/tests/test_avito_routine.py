import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.app.core.avito_bot_engine import ChatContext, is_closing_message, parse_llm_answer, wants_cancel
from src.app.core.avito_quotes import (
    asks_trade_in, basket_categories, booking_needs_trade_quote, payment_only, pickup_plan, price_request, reserve_on_day_of_pickup,
    separate_trade_in, trade_in_only, trade_in_phone, transfer_reply,
)
from src.app.core.avito_routine import (
    asks_for_staff, booking_consent, requires_staff, shop_answers, social_reply,
)

KNOWLEDGE = """ОПЛАТА
Переводом — плюс 3% к цене.

ДОСТАВКА
По Москве — до адреса от 1200 ₽. Оплата устройства курьеру наличными.
В другие регионы — СДЭК по полной оплате. Попроси адрес пункта выдачи.
Самовывоз из магазина бесплатно.

ГАРАНТИЯ И ВОЗВРАТ
12 месяцев гарантии от производителя и 14 дней от магазина. Возврат и претензии передай менеджеру.
"""


@pytest.mark.parametrize(("text", "fragments", "question", "remainder"), [
    ("Какая гарантия?", ["12 месяцев", "14 дней"], None, ""),
    ("А самовывоз есть?", ["бесплатно"], None, ""),
    ("Доставка по Москве есть?", ["1200 ₽", "наличными"], "адрес доставки", ""),
    ("Отправите в Норильск?", ["СДЭК", "по полной оплате"], "пункт выдачи", ""),
    ("Доставка есть?", [], "в какой город", ""),
    ("По чём? И какая гарантия? Доставка в Казань есть?",
     ["12 месяцев", "СДЭК"], "пункт выдачи", "По чём?"),
    ("По чём, какая гарантия и доставка по Москве?",
     ["12 месяцев", "1200 ₽"], "адрес доставки", "По чём"),
    ("Телефон не работает, это гарантия?", [], None, "Телефон не работает, это гарантия?"),
    ("Гарантия и цена на товар?", ["12 месяцев"], None, "цена на товар?"),
])
def test_shop_answers_use_policy_and_leave_independent_questions(text, fragments, question, remainder):
    result = shop_answers(text, KNOWLEDGE, [])
    for fragment in fragments:
        assert fragment in " ".join(result.facts)
    assert "Попроси" not in " ".join(result.facts)
    assert (question is None and result.question is None) or question in result.question
    assert result.remaining == remainder


def test_delivery_can_use_city_already_provided_by_customer():
    result = shop_answers("А доставка есть?", KNOWLEDGE, [
        ("client", "Я из Самары"), ("bot", "Могу подсказать варианты этого телефона."),
    ])
    assert result.facts == ("В другие регионы — СДЭК по полной оплате.",)
    assert "пункт выдачи" in result.question


@pytest.mark.parametrize(("text", "expected"), [
    ("можно позвать менеджера?", True),
    ("Подключите сотрудника пожалуйста", True),
    ("Можно поговорить с живым человеком?", True),
    ("Вы бот?", False),
    ("Не надо подключать менеджера", False),
    ("а на 512 есть?", False),
    ("а сколько с eSIM?", False),
])
def test_real_request_for_staff(text, expected):
    assert asks_for_staff(text) is expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Телефон не работает, хочу вернуть деньги", True),
    ("Можно выставить счёт?", True),
    ("Хочу обсудить оптовый заказ", True),
    ("Почём? Я могу оплатить переводом?", False),
    ("Есть гарантия?", False),
    ("В какой цвет есть?", False),
])
def test_staff_required_only_for_customer_intent(text, expected):
    assert requires_staff(text, "оптовый заказ") is expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Хочу купить, забронируйте", True),
    ("Беру, подъеду к семи", True),
    ("А есть? Мне нужен чёрный", False),
    ("Можно потом забронировать?", False),
    ("Пока не надо бронировать", False),
    ("Не оформляйте, я передумал", False),
    ("Мой номер +7 999 000-00-01", False),
])
def test_booking_needs_customer_agreement(text, expected):
    assert booking_consent(text, []) is expected


def test_contact_reply_can_continue_an_agreed_booking():
    history = [("client", "Беру"), ("bot", "Для брони напишите, пожалуйста, ФИО и телефон.")]
    assert booking_consent("Иванов Иван, +79990000001", history)
    assert not booking_consent("Вот номер +79990000001", history[:-1])
    assert not booking_consent("Вот номер +79990000001", [*history, ("client", "Не хочу бронировать")])


@pytest.mark.parametrize("proposal", [
    "Если я напишу «беру», что дальше?", "Допустим, беру. Что нужно?",
    "Пока думаю, беру ли вообще", "Не оформляй, сначала посмотрю",
])
def test_conditional_purchase_is_not_consent_even_with_contact_later(proposal):
    assert not booking_consent(proposal, [])
    history = [("client", proposal), ("bot", "Для брони укажите имя и телефон.")]
    assert not booking_consent("Иванов Иван, +7 999 000-00-01", history)


@pytest.mark.parametrize("text", [
    "Отмена брони платная?", "Можно ли отменить заказ?", "Как отменить бронь?", "Не надо отменять, приеду",
])
def test_questions_and_negation_do_not_cancel_a_booking(text):
    assert not wants_cancel(text)


@pytest.mark.parametrize("phrase", ["Пачом?", "скок за нал", "что по деньгам", "во что обойдётся?"])
@pytest.mark.parametrize("title", ["AirPods Pro 3", "Samsung Galaxy A57 8/256", "MacBook Pro 14 M5"])
def test_colloquial_price_question_uses_listing_for_different_categories(phrase, title):
    quote = price_request(ChatContext(item_title=title), phrase)
    assert quote and quote.queries and quote.queries[0].reference == "listing"


@pytest.mark.parametrize(("message", "reply"), [
    ("если сегодня подъеду к 6 — успею?", "Если вы про 18:00, успеете."),
    ("подъеду к 22:15 — успею?", "В 22:15 магазин закрыт."),
    ("за полчаса до закрытия норм?", "Да, можно подъехать к 20:00."),
])
def test_arrival_time_uses_shop_hours(message, reply):
    from src.app.core.avito_bot_service import store_visit_reply
    from src.app.schemas.avito_bot import AvitoBotConfig

    cfg = AvitoBotConfig(knowledge="Работаем ежедневно с 10:30 до 20:30.")
    answer, remaining = store_visit_reply(cfg, message)
    assert answer.startswith(reply)
    assert not remaining


def test_financing_and_transfer_do_not_require_the_model():
    assert payment_only("Хочу оплатить картой или переводом")
    assert payment_only("Есть ли кредит и трейд-ин")
    assert not payment_only("А картой?")
    assert not payment_only("Сколько стоит картой?")
    assert transfer_reply("Можно переводом?", KNOWLEDGE) == "Переводом — плюс 3% к цене."
    assert "пока" in transfer_reply("Можно переводом?", "").lower()


def test_social_reply_is_honest_and_does_not_close_payment_followup():
    assert "виртуальный помощник" in social_reply("Вы живой человек?")
    assert social_reply("Здравствуйте") == "Чем могу помочь с покупкой?"
    assert social_reply("Здравствуйте, какая цена?") is None
    assert not is_closing_message("Спасибо! А по карте?")
    assert not is_closing_message("Спасибо, а трейд-ин?")


def test_partial_or_string_typed_model_output_cannot_trigger_an_action():
    assert parse_llm_answer('{"handoff": "false"}').handoff is False
    assert parse_llm_answer('{"reply": {"text": "Куплено"}}').reply == ""
    assert parse_llm_answer('{"reply": "Да", ').malformed is True


def test_basket_does_not_confuse_iphone_pro_max_with_a_macbook():
    ctx = ChatContext()
    assert basket_categories(ctx, "хочу купить айфон 18 про макс", True) == set()
    assert basket_categories(ctx, "если сейчас подъеду, мак и айфон оформишь?", False) == {"computer", "smartphone"}


def test_pickup_can_move_from_tomorrow_to_today():
    history = [("client", "Хочу завтра подъехать к 12"), ("bot", "Бронь день в день.")]
    terms = "Бронь только день в день."
    assert reserve_on_day_of_pickup(pickup_plan("Забронируйте оба", history), terms)
    assert not reserve_on_day_of_pickup(pickup_plan("А если сейчас подъеду?", history), terms)
    assert not pickup_plan("Забронируйте оба с доставкой", history)


@pytest.mark.parametrize("message", [
    "MacBook из объявления почём? И можно ли сдать мой iPhone 14 128 ГБ в трейд-ин?",
    "Могу ли я сдать iPhone 14 на 128? Потом какая цена MacBook без трейд-ина?",
    "Хочу сдать iPhone 14 128 ГБ, а MacBook почём?",
    "iPhone 14 128 ГБ примете в трейд-ин, а сколько стоит MacBook?",
    "MacBook почём, мой iPhone 14 128 ГБ примете в трейд-ин?",
    "По чем MacBook и хочу сдать свой iPhone 14 128ГБ?",
])
def test_mixed_intents_keep_price_and_trade_in_separate(message):
    purchase, trade = separate_trade_in(message)
    assert "macbook" in purchase.lower()
    assert "iphone" not in purchase.lower()
    assert "macbook" not in trade.lower()
    phone = trade_in_phone([], message)
    assert phone.model == "iPhone 14"
    assert phone.attributes["storage_gb"] == 128
    assert asks_trade_in(message)


@pytest.mark.parametrize("message", [
    "Сколько стоит MacBook без трейд-ина?",
    "Какая розничная цена без trade-in?",
    "Не хочу сдавать iPhone 14.",
])
def test_trade_in_exclusion_is_not_an_offer(message):
    assert not asks_trade_in(message)


def test_retail_question_is_not_hidden_by_a_reference_to_a_prior_trade_in():
    text = "А по цене сколько? И с моим трейд-ином что?"
    purchase, trade = separate_trade_in(text)
    assert purchase == "А по цене сколько?"
    assert "моим трейд-ином" in trade
    assert not trade_in_only(text)
    assert asks_trade_in(text)


def test_declined_trade_in_does_not_send_the_old_phone_to_catalog_search():
    text = "А MacBook почём, не хочу сдавать iPhone 14"
    purchase, trade = separate_trade_in(text)
    assert purchase == "А MacBook почём"
    assert "iPhone 14" in trade
    assert not asks_trade_in(text)


@pytest.mark.parametrize("message", [
    "24 и 1 тб", "24/1ТБ", "24 гб ОЗУ и 1 ТБ", "24 оперативки и терабайт", "24 плюс 1024",
    "именно чёрный 24/1 тб",
])
def test_laptop_memory_is_understood_in_short_followups(message):
    ctx = ChatContext(item_title="MacBook Pro 14 M5")
    (query,) = price_request(ctx, message).queries
    assert query.model == "MacBook Pro 14 M5"
    assert query.attributes["ram_gb"] == 24
    assert query.attributes["storage_gb"] == 1024


def test_laptop_ram_survives_separating_payment_and_trade_in_topics():
    ctx = ChatContext(item_title="MacBook Pro 14 M5")
    message = "макбук из объявы 24 и 1 тб черный почем налом и картой? свой айфон 14 128 примете в трейдин?"
    quote = price_request(ctx, message)
    (query,) = quote.queries
    assert query.attributes["ram_gb"] == 24
    assert query.attributes["storage_gb"] == 1024
    assert quote.payment == "card" and quote.trade_in
    assert trade_in_phone([], message).attributes["storage_gb"] == 128


def test_exchange_memory_does_not_leak_after_replacement_or_withdrawal():
    history = [("client", "хочу сдать айфон 14 256"), ("bot", "Уточните состояние iPhone 14.")]
    history += [("client", "нет, в трейд-ин будет iPhone 13 128"), ("bot", "Уточните состояние iPhone 13.")]
    offered = trade_in_phone(history, "батарея 97, стекло родное")
    assert offered.model == "iPhone 13"
    assert offered.attributes["storage_gb"] == 128
    assert booking_needs_trade_quote("Оформляйте", history)
    assert not booking_needs_trade_quote("Оформляйте без трейд-ина", history)
    history.append(("client", "сдавать не буду"))
    assert trade_in_phone(history, "батарея 97, стекло родное") is None
    assert not booking_needs_trade_quote("Оформляйте", history)
