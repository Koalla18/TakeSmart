import pytest

from src.app.core.avito_bot_engine import DEFAULT_TRADE_IN_PRICES
from src.app.core.avito_quotes import assess_trade_in, separate_trade_in


CALLBACK = "Ну что в итоге будет по цене всё вместе с моим айфоном на трейд-ин?"
OFFER = "Этот пиксель хочу и плойку. Свой айфон 14 могу в зачёт сдать?"
DETAILS = "У моего 128 гигов, аккум 99%, стекло родное. А сам пиксель по карте сколько выйдет?"


def assess(history, text=CALLBACK, policy=DEFAULT_TRADE_IN_PRICES):
    return assess_trade_in(history, text, policy)


def turns(*messages):
    return [("client", text) for text in messages]


def test_trade_callback_preserves_buyer_condition_after_intervening_retail_turns():
    history = [
        ("client", OFFER), ("bot", "Для оценки напишите память и состояние устройства."),
        ("client", DETAILS), ("bot", "Ваш iPhone 14 оценим после осмотра."),
        ("client", "А плойка с дисководом?"), ("bot", "Да, Slim Disk."),
        ("client", "Когда закрываетесь?"), ("staff", "Ждём до 20:30."),
        ("staff", "Ждём до 20:30."), ("client", "А на 512 сам Pixel есть?"),
    ]
    result = assess(history)
    assert result.phone.model == "iPhone 14"
    assert result.phone.attributes == {"storage_gb": 128}
    assert result.condition_known and result.limit_rub == 15000


@pytest.mark.parametrize("new", [
    "тогда сдаю айфон 15", "нет, в трейд-ин будет iPhone 15", "сдам iPhone 15 вместо него",
])
def test_changing_the_offered_phone_discards_old_size_and_condition(new):
    history = turns(OFFER, DETAILS, new)
    result = assess(history)
    assert result.phone.model == "iPhone 15" and not result.phone.attributes
    assert not result.condition_known and result.limit_rub == 20000


def test_same_model_restatement_keeps_reports_and_fixing_capacity_overrides_old_value():
    history = turns(OFFER, DETAILS, "да, сдам тот же iPhone 14", "мой 256, а не 128")
    result = assess(history)
    assert result.phone.attributes["storage_gb"] == 256 and result.condition_known
    new_phone = assess(history, "сдам другой такой же iPhone 14")
    assert not new_phone.condition_known and "storage_gb" not in new_phone.phone.attributes


@pytest.mark.parametrize("cancel", [
    "передумал свой сдавать", "не сдаю", "свой телефон я оставлю себе", "давайте без трейд-ина",
    "сдам Pixel 9 вместо него",
])
def test_withdrawal_and_replacement_never_credit_the_old_phone(cancel):
    result = assess(turns(OFFER, DETAILS, cancel))
    assert result.phone is None and result.limit_rub is None and not result.condition_known


def test_seller_claims_and_retail_conditions_are_not_buyer_evidence():
    history = [("client", "сдам айфон 14 128"), ("staff", "Батарея 99%, экран меняли. Оценка 50 000 ₽."),
               ("bot", "Батарея 99%, экран меняли. Оценка 50 000 ₽."),
               ("client", "А у вашего пикселя экран родной?")]
    result = assess(history)
    assert not result.condition_known and not result.needs_inspection and result.limit_rub == 15000


def test_inspection_blocks_numeric_limit_and_scoped_corrections_change_eligibility():
    history = turns("сдам айфон 14 128", "экран меняли", "аккумулятор меняли", "поправка: экран не меняли")
    result = assess(history)
    assert result.needs_inspection and result.limit_rub is None
    clarified = assess([*history, ("client", "точнее, аккумулятор тоже родной")])
    assert not clarified.needs_inspection and clarified.limit_rub == 15000
    large = assess(turns("сдам айфон 14 512", "батарея 99"))
    assert large.needs_inspection and large.limit_rub is None


def test_orange_policy_cap_and_nonlisted_devices():
    result = assess([], "сдам iPhone 17 Pro Max 256 Orange. Батарея 99")
    assert result.condition_known and result.limit_rub == 65000
    denied = assess([], "сдам iPhone Duo на 256")
    assert denied.rejection and denied.limit_rub is None
    empty = assess(turns(OFFER, DETAILS), policy="")
    assert empty.limit_rub is None


def test_configured_damage_exclusions_withhold_trade_in_credit():
    damaged = turns(OFFER, DETAILS, "задняя крышка разбита, на дисплее пятна")
    assert assess(damaged).rejection and assess(damaged).limit_rub is None
    assert assess([*damaged, ("client", "проверил, задняя крышка целая")]).rejection
    corrected = assess([*damaged, ("client", "задняя крышка целая, дисплей без пятен")])
    assert not corrected.rejection and corrected.limit_rub == 15000


def test_a_trade_estimate_followup_is_not_a_retail_quote():
    history = turns("Телефон из объявления почём? И iPhone 14 на 128 свой сдаю.")
    message = "У моего экран родной, АКБ 99%, не вскрывался. Сколько примерно дадите?"
    assert not separate_trade_in(message, history)[0]
    assert assess(history, message).limit_rub == 15000
    pending = "Сдаю айфон 13 128, состояние идеал и оригинал, батарея 96 процентов. Сколько оценка?"
    assert not separate_trade_in(pending, [])[0] and assess([], pending).condition_known


def test_trade_declaration_preserves_purchase_after_opposition_or_exclusion():
    history = turns(OFFER, DETAILS)
    retail, trade = separate_trade_in("сдаю его, но покупаю черный пиксель 11 про хл 12/256. Почем этот телефон за наличку?", history)
    assert "пиксель 11" in retail and "пиксель" not in trade
    retail, trade = separate_trade_in("мой без ремонта и 96 акум я говорил. Без обмена за обе позиции какую сумму готовить?", history)
    assert "без ремонта" in trade and retail.startswith("Без обмена")


def test_explicit_basket_recall_obeys_withdrawals_and_unknown_replacements():
    history = turns(OFFER, DETAILS, "Сколько картой за чёрный Pixel?")
    followup = "И сколько у меня выйдет всего?"
    assert assess(history, followup).phone is None
    recalled = assess_trade_in(history, followup, DEFAULT_TRADE_IN_PRICES, recall_offer=True)
    assert recalled.phone.attributes["storage_gb"] == 128 and recalled.condition_known and recalled.limit_rub == 15000
    for reset in ("не сдаю", "сдам другой телефон, не помню какой", "тогда сдам Nokia G100", "вместо него сдам Nokia"):
        withdrawn = assess_trade_in([*history, ("client", reset)], followup, DEFAULT_TRADE_IN_PRICES, recall_offer=True)
        assert withdrawn.phone is None and withdrawn.limit_rub is None, reset


def test_retail_color_does_not_change_old_phone_estimate():
    trade = assess([], "можно сдать свой айфон 14 на 128 в трейд-ин при покупке этого синего?")
    assert trade.phone.attributes == {"storage_gb": 128}


def test_trade_memory_corrections_are_not_requests_to_buy_another_capacity():
    history = turns(OFFER, DETAILS)
    for t, size in (("а если он на 256, я ошибся с памятью старого", 256), ("нет, всё же 128 на сдачу, акб всё те же 99", 128)):
        assert not separate_trade_in(t, history)[0]
        a = assess(history, t)
        assert a.condition_known and a.phone.attributes["storage_gb"] == size
        history.append(("client", t))


def test_purchase_and_exchange_storage_can_be_corrected_in_the_same_turn():
    history = [("client", "Хочу iPad Air на 128. Сдам iPhone 14 128, батарея 99%, без ремонта."),
               ("bot", "iPad Air 128 ГБ — 86 990 ₽ без trade-in")]
    text = "Оговорился, у айфона 256, на планшете оставляем 128. Сколько теперь доплатить?"
    retail, details = separate_trade_in(text, history)
    assert "128" in retail and "256" not in retail and "256" in details
    result = assess(history, text)
    assert result.phone.attributes["storage_gb"] == 256 and result.condition_known
