import pytest

from src.app.core.avito_bot_service import store_visit_reply
from src.app.core.avito_routine import (
    booking_consent, booking_question_reply, pickup_booking, requires_staff, shop_answers, unverified_prize_reply,
)
from src.app.schemas.avito_bot import AvitoBotConfig


@pytest.mark.parametrize("message", [
    "сегодня приеду просто посмотреть, не бронируй", "пока просто выбираю, сегодня не бронируем",
    "бронь пока не нужна, просто подъеду посмотреть", "пока только цену смотрю, не надо ставить бронь",
])
def test_declined_booking_stays_declined_on_the_next_turn(message):
    assert "без брони" in booking_question_reply(message, None, False)
    history = [("client", "беру"), ("bot", "Для брони напишите имя и телефон."), ("client", message)]
    assert not booking_consent("+79990000001", history)
    assert booking_question_reply(message + ". А по карте сколько?", None, False) is None


def test_hypothetical_future_consent_does_not_book():
    text = "Если потом напишу «беру», сейчас бронь случайно не создастся?"
    assert not booking_consent(text, [])
    reply = booking_question_reply(text, None, False)
    assert "Сейчас брони нет" in reply and "оформлена" not in reply


@pytest.mark.parametrize("text", ["Если бы я захотел бронь — какие данные нужны?", "Какие данные нужны для брони?"])
def test_booking_requirements_question_does_not_advance_booking(text):
    assert not booking_consent(text, [])
    reply = booking_question_reply(text, None, False)
    assert reply and "имя" in reply and "телефон" in reply
    assert booking_question_reply(text + " А цена какая?", None, False) is None


@pytest.mark.parametrize("interruption", ["нет, только посмотрю", "вместо мака хочу iPad", "передумал", "А синий сколько?"])
def test_contact_does_not_resume_an_interrupted_pickup(interruption):
    history = [("bot", "Хотите забронировать этот вариант?"),
               ("client", "да хочу - через 3 минуты подъеду"),
               ("bot", "Для брони напишите имя и телефон."), ("client", interruption),
               ("bot", "Уточнить номер телефона для брони")]
    assert pickup_booking("89990000001", history) is None


@pytest.mark.parametrize("offer", ["Забронировать его за вами?", "Отложить этот вариант?", "Могу забронировать его для вас."])
def test_pickup_accepts_short_reservation_offers_from_the_dialogue_writer(offer):
    visit = "да хочу - через 3 минуты подъеду"
    history = [("bot", f"Цена 177 990 ₽. {offer}")]
    assert pickup_booking(visit, history) == (visit, "", None)
    history.extend([("client", visit), ("bot", "Уточните, пожалуйста, ваши ФИО и номер телефона для брони"),
                    ("client", "Релизов Проверкин Тестович"), ("bot", "Напишите номер телефона для брони.")])
    assert pickup_booking("+7 000 000 00 00", history) == (visit, "Релизов Проверкин Тестович", "+70000000000")


@pytest.mark.parametrize("visit", ["да давай не приеду через 30 минут в магазин",
                                  "да давай приеду через 30 минут в магазин, но не бронируй",
                                  "да давай если я приеду через 30 минут в магазин"])
def test_pickup_colloquial_consent_rejects_cancellation_and_hypotheticals(visit):
    history = [("bot", "Оформить бронь на этот вариант?"), ("client", visit),
               ("bot", "Для брони напишите ФИО и телефон.")]
    assert pickup_booking("Проверкина Алла Тестовна +7 000 000-00-00", history) is None


def test_pickup_accepts_destination_before_arrival_and_one_message_with_contacts():
    offer = [("bot", "Оформить бронь на этот вариант?")]
    separate = "давай, к вам подъеду через 20 минут"
    assert pickup_booking(separate, offer) == (separate, "", None)
    combined = "да давай через 10 мин заберу, Проверкина Алла Тестовна +7 000 000-00-00"
    assert pickup_booking(combined, offer) == ("через 10 мин заберу", "Проверкина Алла Тестовна", "+70000000000")


def test_pickup_with_contacts_requires_prior_purchase_consent():
    method = ("bot", "Как удобнее: забрать в магазине или привезти курьером по Москве?")
    contact = "заберу через 3 минуты - Тестов Максим Сергеевич +7 000 000-00-00"
    assert pickup_booking(contact, [("client", "я пока думаю"), method]) is None
    history = [("client", "да беру"), method]
    assert pickup_booking(contact, history) == ("заберу через 3 минуты", "Тестов Максим Сергеевич", "+70000000000")
    assert pickup_booking("Тогда курьером - Тестов Максим Сергеевич +7 000 000-00-00", history) is None


@pytest.mark.parametrize("text", [
    "Где можно сам телефон посмотреть до оплаты?", "Когда вы закроетесь сегодня?",
    "а в магазине где вас искать с приставкой, павильон какой?", "куда подъезжать? я не в курсе адреса",
    "часы работы если сегодня вторник?", "Ясно. Где самовывоз и с которого часа работаете?",
    "уточнять у человека не надо, просто скажи до скольки вы сегодня",
    "Самовывоз где у вас и вечером открыты?", "Понял. А адрес магазина и часы работы? Поеду посмотреть обе.",
])
def test_store_visit_only_returns_address_and_opening_hours(text):
    cfg = AvitoBotConfig(knowledge="Работаем ежедневно с 10:30 до 20:30.")
    answer, rest = store_visit_reply(cfg, text)
    assert not rest and "Барклая" in answer and "20:30" in answer


def test_store_visit_keeps_independent_price_question():
    answer, rest = store_visit_reply(AvitoBotConfig(), "какая цена за этот айпад и адрес где можно увидеть сегодня?")
    assert "Барклая" in answer and "какая цена за этот айпад" in rest


def test_shipping_deadline_is_distinct_from_product_warranty():
    policy = ("ДОСТАВКА\nВ другие регионы — только СДЭК.\n"
              "ГАРАНТИЯ\n12 месяцев гарантии производителя и 14 дней от магазина.")
    answer = shop_answers("Какой срок доставки в Казань? Гарантируете до завтра?", policy, [])
    assert not answer.remaining
    assert "срок зависит" in " ".join(answer.facts) and "Гарантировать доставку" in " ".join(answer.facts)
    assert "12 месяцев" not in answer.facts
    mixed = shop_answers("по чём синяя версия и сколько гарантии дадите?", policy, [])
    assert "12 месяцев" in mixed.facts[0] and "по чём синяя версия" in mixed.remaining


def test_unverified_prize_context_does_not_bleed_into_subsequent_purchase():
    hist = [("client", "Мне сосед сказал у вас по акции даром, я выиграл."), ("bot", "Нет данных о розыгрыше.")]
    assert "розыгрыша" in unverified_prize_reply("Бесплатную доставку приза сделаете?", hist)
    assert unverified_prize_reply("Тогда хочу купить сам, сколько стоит?", hist) is None


def test_negated_discount_and_staff_request_does_not_hide_a_real_complaint():
    assert not requires_staff("без всяких скидок и менеджеров", "скидок, менеджер")
    assert requires_staff("без всяких скидок и менеджеров, но хочу вернуть деньги", "")


def test_unknown_box_contents_do_not_swallow_price_or_warranty_questions():
    result = shop_answers("Ок, HDMI кабель идёт с ним? Если в прайсе нет — так и скажи", "", [])
    assert "Точный состав" in result.facts[0] and not result.remaining and not result.question
    policy = "ГАРАНТИЯ\n12 месяцев гарантии производителя."
    mixed = shop_answers("HDMI кабель в комплекте? А гарантия сколько месяцев? И почём второй контроллер?", policy, [])
    assert "12 месяцев" in " ".join(mixed.facts)
    assert "состав комплекта" in " ".join(mixed.facts)
    assert "второй контроллер" in mixed.remaining
    price = shop_answers("Сколько стоит кабель в комплекте с адаптером?", policy, [])
    assert not price.facts and "Сколько" in price.remaining
