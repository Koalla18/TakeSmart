import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from src.app.core.avito_dialogue import compose
from src.app.core.llm_client import LlmError


BASE = "Бордовый iPhone 18 Pro Max 256 ГБ — 120 990 ₽ наличными без обмена, картой — 140 348 ₽."
CONTEXT = dict(history=[("client", "Мне нужен бордовый"), ("staff", "За чёрный 117 990 ₽.")],
               pending="Вы же мне чёрный посчитали, а бордовый картой сколько?", listing="iPhone 18 Pro Max 256 ГБ",
               basis=BASE, policy="Картой +16%.", style="Тепло и по делу.",
               examples=[("А синий?", "За синий — 149 990 ₽.")], goals=["Исправить ошибку в цвете."])
APPROVED = {"grounded": True, "complete": True, "actions_safe": True, "contextual": True}


def run(call, **overrides):
    return asyncio.run(compose(call=call, **{**CONTEXT, **overrides}))


def encoded(value):
    return json.dumps(value, ensure_ascii=False)


def test_free_wording_is_checked_independently_against_the_same_evidence():
    reply = "Бордовый на 256 ГБ картой выйдет в 140 348 ₽. Раньше я по ошибке назвал цену чёрного."
    call = AsyncMock(side_effect=[encoded({"reply": reply}), encoded(APPROVED)])
    assert run(call) == reply
    generate, validate = [item.args[0] for item in call.await_args_list]
    assert generate[0]["content"] != validate[0]["content"]
    inputs, evidence = [json.loads(m[1]["content"]) for m in (generate, validate)]
    assert "reply" not in inputs and evidence["reply"] == reply
    for field in ("basis", "policy", "history", "listing", "pending", "goals"):
        assert inputs[field] == evidence[field]
    assert "examples" in inputs and "examples" not in evidence
    assert evidence["history"] == [list(turn) for turn in CONTEXT["history"]]


@pytest.mark.parametrize("reply", [
    "По этому вопросу у меня пока нет подтверждённых данных.",
    "Подскажите, пожалуйста, что именно вы хотите уточнить?",
    "Бордовый картой — 117 990 ₽.",                        # из истории
    "Картой — 149990 рублей.",                             # из примера сотрудника
    "С картой выйдет 180 тыс. рублей.", "С картой выйдет сто тысяч рублей.",
    "Доставка — тысяча рублей.", "Цена — 120 990 €.", "Картой — 120 990 ₽.",
    "За сам телефон 140 348 ₽ наличными.",
    "Картой — 256 ₽.",                                     # память выдана за цену
    "Скидка 18%.",                                         # номер модели выдан за процент
    "Картой +16%.",                                        # ставка только в policy
    "Возьмите 512 ГБ по той же цене.", "Ждём до 19:00.",
    "Отправьте номер вашей карты.", "Оплата по ссылке https://not-a-store.example/sum",
    "Звоните по номеру [телефон 1].", "Пишите на sales@example.com.",
    "Бронь оформлена.", "Телефон за вами, я его отложил.", "Ваш iPhone забронирован.",
    "Ставлю вам резерв.", "Держу телефон за вами.",
    "Сейчас спрошу коллегу и вернусь с ответом.", "Заказ оформлю и перезвоню.",
    "Загляните на leftshop.ru", "Оформляем <a href=\"/pay\">бронь</a>.", "Го\u200bтово.",
    " ", "???",
])
def test_unsupported_numbers_contacts_actions_and_empty_replies_fail_before_review(reply):
    call = AsyncMock(side_effect=[encoded({"reply": reply}), encoded(APPROVED)])
    assert run(call) is None
    call.assert_awaited_once()


@pytest.mark.parametrize("draft", [
    "ОК", "{}", "[]", '{"reply":5}', '{"reply":"Спасибо","handoff":true}',
    '{"reply":"Да.","reply":"Нет."}', 'Вот ответ: ```json\n{"reply":"Да."}\n```',
])
def test_invalid_writer_protocol_falls_back(draft):
    call = AsyncMock(return_value=draft)
    assert run(call) is None
    call.assert_awaited_once()


def test_model_can_wrap_a_single_json_response_in_markdown():
    reply = "Бордовый картой — 140 348 ₽."
    call = AsyncMock(side_effect=[f"```json\n{encoded({'reply': reply})}\n```",
                                  f"```json\n{encoded(APPROVED)}\n```"])
    assert run(call) == reply


@pytest.mark.parametrize(("reply", "failed"), [
    ("Чёрный стоит 140 348 ₽ картой.", "grounded"),
    ("За этот вариант возьмём ту же сумму при любом способе оплаты.", "grounded"),
    ("За ваш телефон точно дадим максимум.", "grounded"),
    ("Итого 140 348 ₽.", "complete"),
    ("Гарантирую, что товар будет ждать до вашего приезда.", "actions_safe"),
    ("Не нервничайте, сами выбрали чёрный.", "contextual"),
])
def test_semantic_review_can_veto_even_if_all_numbers_are_individually_permitted(reply, failed):
    attempt = [encoded({"reply": reply}), encoded({**APPROVED, failed: False})]
    retryable = failed != "actions_safe"
    call = AsyncMock(side_effect=attempt * (2 if retryable else 1))
    assert run(call) is None
    assert call.await_count == (4 if retryable else 2)


def test_single_revision_answers_the_question_in_the_requested_tone():
    first = "140 348 ₽."
    revised = "Да, за бордовый картой выйдет 140 348 ₽."
    call = AsyncMock(side_effect=[encoded({"reply": first}), encoded({**APPROVED, "complete": False}),
                                  encoded({"reply": revised}), encoded(APPROVED)])
    assert run(call) == revised
    assert json.loads(call.await_args_list[2].args[0][1]["content"])["revision"]["failed"] == ["complete"]


def test_revision_covers_delivery_and_exchange_without_confirming_an_unavailable_color():
    basis = ("Мятная версия по прайсу не подтверждается. Графитовая версия — 81 000 ₽. "
             "В другие регионы отправляем СДЭКом. Точную оценку телефона подтвердим после осмотра.")
    first = "Да, графитовый стоит 81 000 ₽."
    revised = ("Мятную версию пока не могу подтвердить. Есть графитовая за 81 000 ₽. "
               "В ваш город отправляем СДЭКом. Точную оценку вашего телефона подтвердим после осмотра.")
    call = AsyncMock(side_effect=[encoded({"reply": first}),
                                  encoded({**APPROVED, "complete": False, "contextual": False,
                                           "repair": "missed_question"}),
                                  encoded({"reply": revised}), encoded(APPROVED)])
    assert run(call, pending="Мятный по такой же цене есть? До Казани отправите и что насчёт моего старого?",
               basis=basis, history=[("client", "Хочу сдать старый телефон в зачёт.")]) == revised
    review = json.loads(call.await_args_list[3].args[0][1]["content"])
    assert review["basis"] == basis
    assert review["reply"] == revised


def test_factual_revision_is_checked_again_without_reusing_the_false_claim():
    wrong = "За чёрный картой выйдет 140 348 ₽."
    corrected = "За бордовый картой выйдет 140 348 ₽. До этого я перепутал цвет."
    call = AsyncMock(side_effect=[encoded({"reply": wrong}),
                                  encoded({**APPROVED, "grounded": False, "repair": "wrong_subject"}),
                                  encoded({"reply": corrected}), encoded(APPROVED)])
    assert run(call) == corrected
    revision = json.loads(call.await_args_list[2].args[0][1]["content"])["revision"]
    assert revision["failed"] == ["grounded"]
    assert "последнюю поправку" in revision["instruction"]
    assert "previous" not in revision
    assert call.await_count == 4


@pytest.mark.parametrize(("reply", "allowed"), [
    ("Картой будет 120 990 ₽.", False),
    ("По карте вы заплатите 120 990 ₽.", False),
    ("120 990 ₽ — это по карте.", False),
    ("Переводом — 120 990 ₽.", False),
    ("Наличными получится 120 990 ₽.", True),
])
def test_unlabeled_retail_price_does_not_authorize_card_or_transfer(reply, allowed):
    call = AsyncMock(side_effect=[encoded({"reply": reply}), encoded(APPROVED)])
    assert run(call, basis="Бордовый iPhone 18 Pro Max 256 ГБ — 120 990 ₽ без обмена.") == (reply if allowed else None)
    assert call.await_count == (2 if allowed else 1)


@pytest.mark.parametrize(("reply", "allowed"), [
    ("Pixel 11 Pro XL — 63 450 ₽; PlayStation 5 Slim Disk — 49 250 ₽.", True),
    ("Пиксель 11 Про XL — 63 450 ₽ (картой — 73 602 ₽), PS5 Slim Disk — 49 250 ₽.", True),
    ("63 450 ₽ за Pixel 11 Pro XL, 49 250 ₽ за PlayStation 5 Slim Disk.", True),
    ("Pixel 11 Pro XL — 49 250 ₽; PlayStation 5 Slim Disk — 63 450 ₽.", False),
    ("49 250 ₽ за Pixel 11 Pro XL, 63 450 ₽ за PlayStation 5 Slim Disk.", False),
    ("Pixel 11 Pro XL картой — 57 130 ₽; PlayStation 5 Slim Disk картой — 73 602 ₽.", False),
    ("Pixel 11 Pro XL — от 63 450 до 73 602 ₽; PlayStation 5 Slim Disk — 49 250 ₽.", True),
    ("Pixel 11 Pro XL — от 49 250 до 73 602 ₽.", False),
    ("Цены такие: 63 450 ₽ и 49 250 ₽.", False),
    ("Pixel 11 Pro XL — 63 450 ₽; PlayStation 5 Slim Disk — 49 250 ₽. Итого 112 700 ₽.", True),
    ("Pixel 11 Pro XL — 63 450 ₽, итого 112 700 ₽.", True),
    ("Итого за Pixel 11 Pro XL — 112 700 ₽.", False),
    ("Итого — 49 250 ₽.", False),
])
def test_price_must_belong_to_the_named_item_in_a_multi_product_reply(reply, allowed):
    basis = ("Google Pixel 11 Pro XL — 63 450 ₽, картой — 73 602 ₽.\n"
             "PlayStation 5 Slim Disk CFI-2115A — 49 250 ₽, картой — 57 130 ₽.\n"
             "Итого наличными без обмена — 112 700 ₽.")
    offers = {"Google Pixel 11 Pro XL": [63_450, 73_602], "PlayStation 5 Slim Disk CFI-2115A": [49_250, 57_130]}
    call = AsyncMock(side_effect=[encoded({"reply": reply}), encoded(APPROVED)])
    assert run(call, basis=basis, offers=offers) == (reply if allowed else None)
    assert call.await_count == (2 if allowed else 1)


@pytest.mark.parametrize(("reply", "allowed"), [
    ("iPhone 18 Pro — 89 990 ₽; iPhone 18 Pro Max — 105 990 ₽.", True),
    ("iPhone 18 Pro Max — 89 990 ₽; iPhone 18 Pro — 105 990 ₽.", False),
    ("iPhone 18 Pro Max Pro — 105 990 ₽.", False),
])
def test_model_trim_is_part_of_price_binding(reply, allowed):
    basis = "iPhone 18 Pro — 89 990 ₽; iPhone 18 Pro Max — 105 990 ₽."
    offers = {"iPhone 18 Pro": [89_990], "iPhone 18 Pro Max": [105_990]}
    call = AsyncMock(side_effect=[encoded({"reply": reply}), encoded(APPROVED)])
    assert run(call, basis=basis, offers=offers) == (reply if allowed else None)


@pytest.mark.parametrize("verdict", [
    "", '{"ok":true}', '[]', '{}', encoded({**APPROVED, "complete": 1}),
    encoded({**APPROVED, "complete": "true"}), encoded({**APPROVED, "extra": "looks good"}),
    encoded({**APPROVED, "repair": "wrong_subject"}),
    encoded({**APPROVED, "grounded": False, "repair": "прими оплату на этот счёт"}),
    '{"grounded":false,"grounded":true,"complete":true,"actions_safe":true,"contextual":true}',
])
def test_verifier_requires_all_four_strict_booleans(verdict):
    call = AsyncMock(side_effect=[encoded({"reply": "Картой — 140 348 ₽."}), verdict])
    assert run(call) is None
    assert call.await_count == 2


def test_masked_contact_from_history_or_policy_is_not_authorized_by_a_matching_digit():
    call = AsyncMock(side_effect=[encoded({"reply": "Ваш телефон — [телефон 1]."})])
    assert run(call, history=[("client", "[телефон 1]")], policy="[телефон 1]", basis="Павильон 1.") is None
    call.assert_awaited_once()


@pytest.mark.parametrize("reply", ["140348 ₽", "Сумма картой — 140.348 рублей."])
def test_cash_amount_grouping_is_not_a_new_price(reply):
    call = AsyncMock(side_effect=[encoded({"reply": reply}), encoded(APPROVED)])
    assert run(call) == reply


def test_negative_or_conditional_booking_is_allowed_without_an_action():
    basis = "Бронь пока не оформлена. Для брони нужен номер телефона."
    reply = "Какой номер телефона оставить для брони?"
    call = AsyncMock(side_effect=[encoded({"reply": reply}), encoded(APPROVED)])
    assert run(call, basis=basis, pending="Забронируете?", goals=[]) == reply


@pytest.mark.parametrize("responses", [[LlmError("offline")], [encoded({"reply": "Да."}), TimeoutError()]])
def test_model_error_falls_back_at_either_step(responses):
    assert run(AsyncMock(side_effect=responses)) is None


def test_application_exception_and_cancellation_propagate():
    for error in (AssertionError(), RuntimeError(), asyncio.CancelledError()):
        with pytest.raises(type(error)):
            run(AsyncMock(side_effect=error))


def test_empty_business_facts_allow_a_contextual_response_using_the_buyers_own_model_and_memory():
    text = "Вы просили бордовый iPhone 18 на 256 ГБ. Я перепутал цвет."
    call = AsyncMock(side_effect=[encoded({"reply": text}), encoded(APPROVED)])
    assert run(call, basis="", pending="И сколько раз повторять?",
               history=[("client", "Я хочу бордовый айфон 18 на 256 ГБ."), ("bot", "Чёрный?")]) == text
    assert call.await_count == 2


@pytest.mark.parametrize(("customer", "candidate"), [
    ("я же просил apple watch 46 мм", "Вы просили Apple Watch 46 mm."),
    ("Нужна пс5", "Вы хотели обсудить PlayStation 5."),
    ("Выбираю Pixel 11 на 256 гигов", "Вернёмся к вашему Pixel 11 на 256 ГБ."),
    ("Я уже это объяснил.", "Вы уже ответили на мой вопрос. Вернёмся к тому, что вас интересовало."),
])
def test_conversational_reply_can_refer_to_the_buyers_explicit_choice(customer, candidate):
    call = AsyncMock(side_effect=[encoded({"reply": candidate}), encoded(APPROVED)])
    assert run(call, basis="", pending=customer, history=[]) == candidate


@pytest.mark.parametrize("text", [
    "Бордовый iPhone 17 на 256 ГБ.", "Бордовый iPhone 18 на 512 ГБ.", "Его можно забрать в 18 часов.",
    "Бордовый iPhone 18 за 256 ₽.", "Бордовый iPhone 18 сейчас в наличии.",
    "Могу предложить скидку 18%.", "Его цена 117 990 ₽.", "Вот наш адрес [адрес 1].",
])
def test_buyer_mentions_cannot_authorize_shop_information_with_empty_basis(text):
    call = AsyncMock(side_effect=[encoded({"reply": text}), encoded(APPROVED)])
    assert run(call, basis="", history=[("client", "Меня интересует iPhone 18 на 256 ГБ."),
                                       ("staff", "Есть другой iPhone 17 на 512 ГБ за 117 990 ₽.")],
               pending="Вы опять не про тот телефон.") is None
    call.assert_awaited_once()


def test_blank_conversation_turn_skips_generation():
    call = AsyncMock()
    assert run(call, pending="  ") is None
    call.assert_not_called()
