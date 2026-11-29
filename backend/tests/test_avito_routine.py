import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.app.core.avito_bot_engine import is_closing_message, parse_llm_answer, wants_cancel
from src.app.core.avito_bot_engine import ChatContext
from src.app.core.avito_quotes import basket_categories, payment_only, pickup_plan, reserve_on_day_of_pickup, transfer_reply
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


@pytest.mark.parametrize("text", [
    "Отмена брони платная?", "Можно ли отменить заказ?", "Как отменить бронь?", "Не надо отменять, приеду",
])
def test_questions_and_negation_do_not_cancel_a_booking(text):
    assert not wants_cancel(text)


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
