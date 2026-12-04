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
    asks_for_staff, asks_store_visit, booking_consent, booking_details_reply, clarification_for, requires_staff, shop_answers, social_reply,
    pauses_purchase, timed_booking_prompt, unverified_prize_reply,
)


@pytest.mark.parametrize("message", [
    "Спасибо, что разобрались. Мне надо с мужем посоветоваться, я пока просто смотрю.",
    "Я ещё посоветуюсь с женой и напишу позже.",
    "Пока не оформляйте. Я подумаю.",
])
def test_recognizes_purchase_pause(message):
    assert pauses_purchase(message)


@pytest.mark.parametrize("message", [
    "Я пока просто смотрю, а сколько картой?",
    "Я подумаю, но пришлите адрес",
    "Спасибо. Я ещё посоветуюсь с женой и уточните про кредит.",
])
def test_purchase_pause_does_not_hide_another_request(message):
    assert not pauses_purchase(message)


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
    ("Сколько месяцев у вас гарантия на ноутбук из объявления?", ["12 месяцев"], None, ""),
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


@pytest.mark.parametrize("text", [
    "Я в Казани, оба СДЭКом реально?", "оба сдеком реально? Я в Казани.",
    "Я из Самары.\n\nМожно до пункта выдачи?", "В ПВЗ Казани доставляете?",
    "до ПВЗ в Казани?", "В Казань через CDEK можно?", "А до Уфы СДЭКом не отправляете?",
    "В Уфу отправите?", "Я в Уфе, до ПВЗ можно?",
    "не в Москву, в Казань. сколько будет доставка?", "Из Москвы в Казань отправите?",
    "Я из Самары, можно доставку в ПВЗ?",
    "Я в Казани, а сколько доставка?", "В Казань, а сколько за доставку?", "В Самару почём СДЭК?",
])
def test_carrier_and_destination_in_independent_customer_phrases(text):
    result = shop_answers(text, KNOWLEDGE, [])
    assert result.facts == ("В другие регионы — СДЭК по полной оплате.",)
    assert "пункт выдачи" in result.question
    assert not result.remaining


def test_many_intents_survive_shipping_answer():
    result = shop_answers("Привет. Этот пиксель чёрный хочу и ещё плойку с дисководом. "
                          "Свой айфон 13 могу в зачёт сдать? Я в Казани, оба СДЭКом реально?", KNOWLEDGE, [])
    assert "пиксель чёрный хочу и ещё плойку с дисководом" in result.remaining
    assert "Свой айфон 13 могу в зачёт сдать" in result.remaining
    assert "Казани" not in result.remaining
    assert "СДЭК" in " ".join(result.facts)


@pytest.mark.parametrize(("text", "remaining", "fact"), [
    ("Хочу айфон и плойку и сдеком в Уфу", "Хочу айфон и плойку", "СДЭК"),
    ("Хочу айфон 17 с доставкой в Казань", "Хочу айфон 17", "СДЭК"),
    ("В Казань СДЭКом. Картой сколько?", "Картой сколько?", "СДЭК"),
    ("Оплачу картой без доставки", "Оплачу картой", "без доставки"),
    ("Есть гарантия и обмен на мой iPhone 14?", "обмен на мой iPhone 14?", "12 месяцев"),
    ("Гарантия сколько месяцев? И по чём пиксель?", "И по чём пиксель?", "12 месяцев"),
])
def test_other_customer_requests_are_preserved(text, remaining, fact):
    result = shop_answers(text, KNOWLEDGE, [])
    assert result.remaining == remaining
    assert fact in " ".join(result.facts)


@pytest.mark.parametrize("text", [
    "Отправьте фото айфона", "можно отправить видео?", "Отправьте мне реквизиты",
    "не отправляйте мне фото", "Отправьте номер заказа, я из Казани",
    "Если без гарантии, будет дешевле?", "Телефон не работает, как отправить вам на возврат?",
])
def test_keywords_cannot_swallow_other_requests(text):
    result = shop_answers(text, KNOWLEDGE, [])
    assert result.remaining == text
    assert not result.facts and result.question is None


def test_photo_request_gets_an_explicit_text_reply():
    reply = clarification_for("Отправьте фото айфона, я из Казани")
    assert "фото" in reply and "нет" in reply and "доставк" not in reply


@pytest.mark.parametrize("text", [
    "Доставка не нужна, заберу сам", "Не доставкой, хочу забрать в магазине",
    "не нужна доставка", "Не отправляйте в Казань", "СДЭКом не надо, заберу сам",
    "Курьером не хочу, заберу сам",
])
def test_declining_shipping_never_prompts_for_destination(text):
    result = shop_answers(text, KNOWLEDGE, [])
    assert result.facts and result.question is None and not result.remaining
    assert "полной оплате" not in " ".join(result.facts)


def test_carrier_alone_does_not_determine_customer_city():
    assert "в какой город" in shop_answers("СДЭКом сколько стоит?", KNOWLEDGE, []).question
    result = shop_answers("Москва, до ПВЗ СДЭКа сможете?", KNOWLEDGE, [])
    assert result.facts[0].startswith("По Москве")
    previous = [("bot", "Подскажите, пожалуйста, в какой город нужна доставка?")]
    result = shop_answers("Казань", KNOWLEDGE, previous)
    assert "по полной оплате" in result.facts[0]
    assert "пункт выдачи" in result.question
    link = shop_answers("Отправьте мне ссылку на СДЭК", KNOWLEDGE, previous)
    assert not link.facts and "ссылка" in link.question and "город" not in link.question


def test_street_abbreviation_does_not_trigger_repeated_request_for_address():
    text = "СДЭКом в Казань в пункт выдачи на ул. Пушкина, д. 14"
    result = shop_answers(text, KNOWLEDGE, [])
    assert result.facts and not result.remaining and result.question is None
    history = [("bot", "Подскажите, пожалуйста, какой пункт выдачи СДЭК вам удобен?")]
    result = shop_answers("ПВЗ на ул. Пушкина, д. 14", KNOWLEDGE, history)
    assert "адрес" in result.facts[0]
    assert result.question is None and not result.remaining


@pytest.mark.parametrize("text", [
    "Где вас искать и во сколько закрываетесь?", "просто скажи адрес магазина",
    "По какому адресу в Москве забирать, если сам поеду?", "ясно, с адресом напомнишь?",
    "доброго времени суток, вы сегодня открыты?",
])
def test_standalone_shop_visit_words(text):
    assert asks_store_visit(text)


@pytest.mark.parametrize("text", [
    "В Москве в ПВЗ по какому адресу забирать?", "Напомните адрес и сколько по карте?",
    "Адрес отправить для доставки?", "Где найти мой заказ?",
])
def test_store_visit_will_not_consume_other_requests(text):
    assert not asks_store_visit(text)


def test_explicit_question_about_bot_identity():
    assert "виртуальный помощник" in social_reply("кто вы, бот?")
    assert social_reply("кто вы, бот? сколько 256 стоит?") is None


def test_unverified_prize_reference_is_not_a_delivery_request():
    history = [("client", "Я выиграл айпад"), ("bot", "У нас нет подтверждения этого розыгрыша.")]
    assert "розыгрыша" in unverified_prize_reply("курьер его привезёт бесплатно как приз?", history)
    assert unverified_prize_reply("Тогда хочу купить сам. А СДЭК есть?", history) is None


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


def test_booking_details_stay_in_the_booking_flow_instead_of_triggering_price_search():
    prompt = ("Отлично! Можем забронировать MacBook на сегодня — напишите, ко скольки вас ждать, "
              "ФИО и номер телефона.")
    history = [("client", "Беру MacBook"), ("bot", prompt)]

    reply = booking_details_reply("Антон Иванов\n89991234455", history)
    assert reply == "Спасибо, Антон! К скольки вас сегодня ждать?"

    history.append(("client", "Антон Иванов\n89991234455"))
    history.append(("bot", "Да, верно, ФИО и номер записал. Осталось уточнить время: к скольки вас ждать?"))
    reply = booking_details_reply("к 18 59", history)
    assert reply == "Спасибо, записал время — сегодня к 18:59. Оформить бронь на это время?"
    assert booking_consent("да", [*history, ("bot", reply)])


def test_booking_details_do_not_override_a_new_price_or_trade_in_question():
    prompt = "Можем забронировать MacBook. Напишите, пожалуйста, ФИО и телефон."
    history = [("bot", prompt)]
    assert booking_details_reply("Иванов Иван +79990000001, а по карте сколько?", history) is None
    assert booking_details_reply("Уже отправил, а сколько стоит?", history) is None


def test_booking_details_correction_uses_existing_contact_and_asks_only_for_time():
    history = [
        ("client", "Антон Иванов 89991234455"),
        ("bot", "По MacBook вам подсказать цену или доступные комплектации?"),
        ("client", "Нет, вы же спросили ФИО для брони"),
    ]
    prompt = "Можем забронировать MacBook — напишите, ко скольки вас ждать, ФИО и номер телефона."
    assert booking_details_reply("Нет, вы же спросили про мою ФИО для брони", [*history, ("bot", prompt)]) == (
        "Да, верно, ФИО и номер записал. Осталось уточнить время: к скольки вас ждать?"
    )


def test_explicit_pickup_time_requests_only_missing_contacts():
    hours = ("10:30", "20:30")
    reply = timed_booking_prompt("Отложите мне на сегодня к 17 часам", [], hours)
    assert "17:00" in reply and "ФИО" in reply and "номер телефона" in reply and "скольки" not in reply
    reply = timed_booking_prompt("забронируйте на сегодня к 17:30", [("client", "Мой телефон +79990000001")], hours)
    assert "17:30" in reply and "ФИО" in reply and "телефона" not in reply
    assert "закрыт" in timed_booking_prompt("отложите к 21:00", [], hours)
    assert "19:00?" in timed_booking_prompt("отложите к 7", [], hours)
    for other in ("Не бронируйте к 17", "К 17 приеду", "Забронируйте к 17 и сколько по карте?", "Отложите на завтра к 17"):
        assert timed_booking_prompt(other, [], hours) is None


def test_tomorrow_visit_does_not_promise_stock_or_revive_a_reservation():
    from src.app.core.avito_bot_service import store_visit_reply
    from src.app.schemas.avito_bot import AvitoBotConfig

    cfg = AvitoBotConfig(knowledge="Работаем ежедневно с 10:30 до 20:30.")
    reply, remaining = store_visit_reply(cfg, "Если приеду завтра, можно будет купить?")
    assert not remaining and "завтра с 10:30 до 20:30" in reply and "проверить наличие" in reply
    assert "бронь" not in reply and "в наличии" not in reply
    for other in ("А завтра можно?", "Завтра можно купить картой?", "Если приеду завтра, какой будет цена?"):
        assert store_visit_reply(cfg, other)[0] is None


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


def test_coming_to_the_store_is_recognized_as_pickup():
    history = [("client", "Когда можно к вам подойти?")]
    assert pickup_plan("Да, оформите бронь", history) == "Когда можно к вам подойти?"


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


def test_booking_time_after_a_split_reply_preserves_the_name_and_current_visit_day():
    history = [
        ("client", "Хотел забрать завтра"),
        ("bot", "Для брони на завтра напишите имя и телефон."),
        ("client", "Антон Иванов"),
        ("bot", "Во сколько вас ожидать сегодня?"),
        ("bot", "Телефон пришлите, как будет удобно — без номера бронь не оформлю."),
    ]
    answer = booking_details_reply("к 18 59, сегодня", history)
    assert "сегодня к 18:59" in answer and "номер телефона" in answer
    assert "ФИО" not in answer and "оформлена" not in answer
    assert booking_details_reply("к 18 59", [*history, ("client", "Бронь отменяем"), ("bot", "Хорошо.")]) is None


def test_delivery_payment_preserves_the_item_and_respects_the_local_cash_policy():
    policies = ("ДОСТАВКА\nВ другие регионы — только СДЭК. Оплата переводом +3% к стоимости.\n"
                "По Москве — до адреса. За доставку оплата сразу переводом, за устройство — курьеру наличными.")
    text = "А за сами наушники сколько перевести при доставке?"
    regional = shop_answers(text, policies, [("client", "Я в Казани")])
    assert "перевести" in regional.remaining and "наушники" in regional.remaining
    moscow = shop_answers(text, policies, [("client", "Я в Москве")])
    assert "наличными" in moscow.remaining and "перевести" not in moscow.remaining
    assert "курьеру наличными" in " ".join(moscow.facts)


def test_shop_phone_only_comes_from_the_store_section():
    policies = "МАГАЗИН\nТелефон +7 (999) 000-00-01.\nБРОНЬ\nПример для заказа +7 (999) 000-00-02."
    question = "Номер телефона магазина подскажете?"
    assert shop_answers(question, policies, []).facts == ("Телефон магазина — +7 (999) 000-00-01.",)
    assert "000-00-02" not in " ".join(shop_answers(question, policies.split("БРОНЬ")[1], []).facts)


def test_standalone_name_is_scoped_to_the_request_and_masked_in_model_history():
    from src.app.core.avito_bot_engine import PiiMasker
    from src.app.core.avito_routine import booking_history

    history = [("bot", "Напишите имя и телефон для брони."), ("client", "Антон Иванов")]
    answer = booking_details_reply("Антон Иванов", history[:1])
    assert answer and "номер телефона" in answer and "ФИО" not in answer
    masker = PiiMasker()
    assert "Антон" not in masker.mask(booking_history(history)[-1][1])
    assert booking_history([("bot", "Какой товар ищете?"), history[1]])[-1] == history[1]
    assert booking_history([history[0], ("client", "Гугл Пиксель")])[-1] == ("client", "Гугл Пиксель")
