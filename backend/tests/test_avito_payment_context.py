from src.app.core.avito_bot_engine import ChatContext
from src.app.core.avito_quotes import asks_card, bargaining, payment_only, price_request, separate_trade_in


def test_only_explain_card_markup_when_it_is_the_subject():
    from src.app.core.avito_quotes import mentions_card_fee

    assert mentions_card_fee("Сколько картой и какая комиссия?")
    for phrase in ("Сколько картой и какой процент по кредиту?", "Аккум 99 процентов. А по карте сколько?",
                   "Картой не дороже 90 тысяч, есть такое?"):
        assert not mentions_card_fee(phrase)


def test_supplement_keeps_warranty_and_separate_transfer_policy():
    from src.app.core.avito_quotes import without_retail_prices

    supplement = "При оплате картой плюс 16%, а гарантия 12 месяцев. Переводом +3%."
    assert without_retail_prices(supplement, card_answered=True) == "Гарантия 12 месяцев. Переводом +3%."


def test_card_questions_distinguish_payment_from_sim_map_and_negation():
    for phrase in ("нал / карта", "а на карте тогда сколько спишут?", "сколько с карты спишут?"):
        assert asks_card(phrase), phrase
    for phrase in ("с физической SIM-картой", "покажите на карте города",
                   "заплачу не картой, только наличными", "картой не буду"):
        assert not asks_card(phrase), phrase
    assert asks_card("с обычной сим-картой — сколько картой?")


def test_colloquial_payment_questions_keep_the_quoted_variant():
    ctx = ChatContext("iPhone 17 256 ГБ, Blue", None, None, [],
                      {"model": "iPhone 17", "brand": "Apple", "category": "smartphone",
                       "attributes": {"storage_gb": 256, "color": "black"}, "reference": "conversation"})
    for phrase in ("А если наликом?", "Мерси. И всё же можно картой?", "а на карте тогда сколько спишут?"):
        assert not payment_only(phrase), phrase
        quote = price_request(ctx, phrase)
        assert quote and len(quote.queries) == 1, phrase
        assert quote.queries[0].attributes == {"storage_gb": 256, "color": "black"}
        assert quote.payment == (None if "наликом" in phrase else "card")


def test_physical_card_in_phone_configuration_is_sim_and_can_coexist_with_card_payment():
    ctx = ChatContext("iPhone 17 Pro 256 ГБ, eSIM", None, None, [])
    question = "Почём iPhone 17 Pro 256 Silver с физ. картой? Будет работать в России?"
    quote = price_request(ctx, question)
    assert quote and quote.payment is None
    assert quote.queries[0].attributes["sim"] == "has_physical"
    assert not asks_card(question)
    assert asks_card(question + " А картой сколько выйдет?")
    assert asks_card("Можно оплатить физической банковской картой?")


def test_cash_or_card_question_about_previous_category():
    ctx = ChatContext("Pixel 11 Pro XL", None, None, [],
                      {"model": "AirPods Pro 3", "brand": "Apple", "category": "headphones",
                       "attributes": {}, "reference": "conversation"})
    quote = price_request(ctx, "А картой наушники сколько будут?")
    assert quote and quote.queries[0].model == "AirPods Pro 3"
    for phrase in ("а картой наушники Sony сколько будут?", "а картой другие наушники сколько будут?"):
        quote = price_request(ctx, phrase)
        assert not quote or not quote.queries, phrase


def test_keep_old_phone_during_mac_payment_request():
    retail, exchange = separate_trade_in("Свой айфон я оставлю себе, по карте мак сколько выйдет?")
    assert retail == "по карте мак сколько выйдет?"
    assert exchange == "Свой айфон я оставлю себе"


def test_payment_confirmation_resolves_one_category_from_two_offers():
    choices = [
        {"model": "iPhone 17", "brand": "Apple", "category": "smartphone", "attributes": {"storage_gb": 256}},
        {"model": "AirPods Pro 3", "brand": "Apple", "category": "headphones", "attributes": {}},
    ]
    ctx = ChatContext("iPhone 17", None, None, [], {"options": choices})
    quote = price_request(ctx, "А именно наушники по карте 20 868, правильно?")
    assert quote.confirmation and quote.payment == "card"
    assert [q.model for q in quote.queries] == ["AirPods Pro 3"]


def test_prices_for_two_different_products_do_not_ask_the_buyer_to_pick_one():
    from src.app.core.avito_bot_engine import CatalogItem
    from src.app.core.avito_catalog import Match, ProductQuery, SearchResult
    from src.app.core.avito_quotes import present_exact_quote

    results = []
    for model, category, price in (("iPhone 17", "smartphone", 75990), ("AirPods Pro 3", "headphones", 17990)):
        item = CatalogItem(model, category, price)
        results.append(SearchResult(ProductQuery(model=model, category=category), [Match(item, "exact")], "exact"))
    prices = "iPhone 17 — 75 990 ₽\nAirPods Pro 3 — 17 990 ₽"
    reply = present_exact_quote(results, prices, ask=True)
    assert prices in reply and "по каждому товару" in reply and "?" not in reply


def test_compare_stated_cash_amount_with_exchange_terms_without_creating_a_trade():
    ctx = ChatContext("iPhone 17 256 ГБ, Blue", None, None, [])
    quote = price_request(ctx, "75 990 это нал? или за сдачу?")
    assert quote.confirmation
    assert not quote.trade_in and len(quote.queries) == 1
    assert quote.queries[0].model == "iPhone 17"


def test_bargain_after_comparing_with_the_listing_price():
    phrase = "У вас в объяве 66 667, я бы за 75к забрал, продадите?"
    assert bargaining(phrase)
    assert price_request(ChatContext("iPhone 17 256 ГБ, Blue", None, None, []), phrase).queries
    assert not bargaining("У конкурента за 75к забрал брат, а у вас есть на 512?")
    assert not bargaining("не про торг, просто цена нужна")


def test_compare_buyers_amount_to_one_price_list_variant():
    from decimal import Decimal
    from src.app.core.avito_bot_engine import CatalogItem
    from src.app.core.avito_catalog import Match, ProductQuery, SearchResult
    from src.app.core.avito_quotes import confirm_price

    ctx = ChatContext("iPhone 17 256 ГБ, Blue", None, None, [])
    item = CatalogItem("iPhone 17 256 ГБ, Blue", "smartphone", 75990)
    result = SearchResult(ProductQuery(model="iPhone 17"), [Match(item, "exact")], "exact")
    phrases = [
        ("88 148 по карте без трейд-ина, правильно?", True),
        ("75 990 картой без обмена, правильно?", False),
        ("75 990 наличными и 88 148 картой, правильно?", True),
        ("88 148 наличными и 75 990 картой, правильно?", False),
    ]
    for phrase, correct in phrases:
        reply = confirm_price(ctx, phrase, [result], "Проверенная цена", trade_in_listing=True, card_markup=Decimal(16))
        assert reply.startswith("Да," if correct else "Нет,"), (phrase, reply)


def test_cash_price_confirmation_and_card_wording_in_context():
    from src.app.core.avito_quotes import financing_reply

    ctx = ChatContext("iPad Air 13 M4 2026 Wi-Fi 128 ГБ, Blue", None, None, [])
    quote = price_request(ctx, "Синий айпад из этого объявления на 128 за 80 000 отдадите?")
    assert quote and quote.confirmation and quote.queries[0].attributes["storage_gb"] == 128
    assert "iPad Air 13" in quote.queries[0].model
    assert price_request(ctx, "Продавец называл 30 000, если наличными — это верно?").confirmation
    assert asks_card("по картe сколько выйдет?")  # Latin e from a mixed keyboard.
    assert asks_card("41 748 на карте за А57, правильно?")
    assert not asks_card("у меня на карте осталось 41 748 ₽")
    assert financing_reply("82 990 наличкой без кредита?") == ""


def test_card_amount_after_a_color_choice_and_model_with_bare_capacity():
    ctx = ChatContext("iPhone 17 256 ГБ, Blue", None, None, [])
    for wording in ("Синий iPhone 17 256 SIM + eSIM сколько наличными?", "Сколько стоит айфон 17 256 синий?"):
        quote = price_request(ctx, wording)
        assert quote and not quote.confirmation
        assert quote.queries[0].model == "iPhone 17"
    assert price_request(ctx, "iPhone 17 256 за 75 990 ₽, верно?").confirmation
    for wording in ("Сколько с карты за синий?", "За синий в итоге сколько с карты?", "С карты сколько тогда?"):
        assert price_request(ctx, wording).payment == "card"
    assert not asks_card("Сколько с карты памяти можно перенести?")
    assert not asks_card("Сколько наличными, не с карты?")


def test_four_digit_offer_is_compared_to_the_actual_accessory_price():
    from src.app.core.avito_bot_engine import CatalogItem
    from src.app.core.avito_catalog import Match, ProductQuery, SearchResult
    from src.app.core.avito_quotes import confirm_price

    ctx = ChatContext("Блок Apple 35w", None, None, [])
    item = CatalogItem("Блок Apple 35w", "accessory", 4500)
    result = SearchResult(ProductQuery(model="Блок Apple 35w"), [Match(item, "exact")], "exact")
    for phrase, yes in [("А за 3000 есть?", False), ("За 4500 действительно есть?", True)]:
        reply = confirm_price(ctx, phrase, [result], "4 500 ₽", trade_in_listing=False, card_markup=None)
        assert reply.startswith("Да," if yes else "Нет,"), reply
    from src.app.core.avito_quotes import _buyer_amounts
    values = [v for _, v in _buyer_amounts("Samsung S26 Ultra 16 256 ГБ за 99 990, правильно?")]
    assert values == [99990]


def test_tag_question_confirms_a_price_but_not_an_order_number():
    from src.app.core.avito_quotes import _amount_to_check

    for text in ("Итого 101 990, да?", "101 990 — окончательно?", "101.990 это финал?"):
        assert _amount_to_check(text), text
    for text in ("Мой номер заказа 123456, да?", "Код 98765, правильно?", "Доставка 1 990, да?"):
        assert not _amount_to_check(text), text


def test_terminal_confirmation_after_staff_reply_uses_the_selected_color_and_dotted_price():
    from decimal import Decimal

    from src.app.core.avito_bot_engine import CatalogItem
    from src.app.core.avito_catalog import Match, SearchResult
    from src.app.core.avito_quotes import _buyer_amounts, confirm_price

    ctx = ChatContext("iPhone 18 Pro Max 256 ГБ eSIM", history=[
        ("client", "iPhone 18 Pro Max 256 ГБ eSIM"), ("client", "А бургунди в наличии?"),
        ("staff", "Да, данный цвет в наличии"),
    ])
    for amount, correct in (("136.868", False), ("140.348", True)):
        phrase = f"{amount} это стоимость с учетом оплаты через терминал без trade-in, верно?"
        quote = price_request(ctx, phrase)
        assert quote.confirmation and quote.payment == "card"
        query, = quote.queries
        assert query.attributes == {"color": "burgundy", "storage_gb": 256, "sim": "esim_only"}
        item = CatalogItem("iPhone 18 Pro Max Burgundy", "smartphone", 120990)
        result = SearchResult(query, [Match(item, "exact")], "exact")
        reply = confirm_price(ctx, phrase, [result], "прайс", trade_in_listing=True, card_markup=Decimal(16))
        assert reply.startswith("Да," if correct else "Нет,")
        assert reply.count("140 348 ₽") == 1 and "картой" in reply
    for phrase in ("QR-кодом в магазине", "через терминал", "через SberPay", "СберПэй"):
        assert asks_card(phrase), phrase
    original = ("Какая будет стоимость телефона при оплате через терминал (Сбер пэй или по qr с терминала)? "
                "Интересует бургунди 256гб есим")
    multi = price_request(ChatContext(item_title="iPhone 18 Pro Max, 256 ГБ, eSIM"), original)
    assert multi.payment == "card" and len(multi.queries) == 1
    assert multi.queries[0].attributes == {"storage_gb": 256, "sim": "esim_only", "color": "burgundy"}
    assert not asks_card("Наличными, не через терминал")
    assert not asks_card("в какой терминал аэропорта?")
    assert [v for _, v in _buyer_amounts("На объявлении 119.990")] == [119990]
    assert not _buyer_amounts("03.12.2026 и накопитель 1.024 ТБ")


def test_card_price_for_a_previously_chosen_mac_after_pickup_question():
    mini = {"brand": "Apple", "model": "Mac mini M4", "category": "computer",
            "attributes": {"ram_gb": 16, "storage_gb": 512}, "reference": "conversation"}
    ctx = ChatContext("Samsung Galaxy A57 8/256 ГБ", None, None, [
        ("client", "Лучше возьму мак мини М4 16/512"),
        ("bot", "Mac mini M4 16/512 ГБ — 77 990 ₽ без trade-in"),
        ("client", "Самовывоз где у вас?"),
        ("bot", "Наш адрес — ул. Барклая, 10."),
    ], mini)
    quote = price_request(ctx, "И сколько картой за выбранный мак мини? И память какая была?")
    assert quote and quote.payment == "card"
    assert len(quote.queries) == 1
    assert quote.queries[0].model == "Mac mini M4"
    assert quote.queries[0].attributes["storage_gb"] == 512


def test_current_financing_policy_applies_to_legacy_offers_and_monthly_followups():
    from src.app.core.avito_quotes import current_payment_knowledge
    knowledge = current_payment_knowledge("Картой +16%. Кредит — плюс 15% к стоимости. Переводом +3%.")
    assert knowledge == "Картой +16%. Кредит и рассрочка недоступны. Переводом +3%."
    from src.app.core.avito_quotes import check_financing_claims, financing_reply, monthly_payment_followup

    assert financing_reply("можно кредит и рассрочку?") == "Кредит и рассрочка недоступны."
    assert payment_only("Кредит можно? Сколько конкретно в месяц?")
    assert payment_only("А есть рассрочка без процентов?")
    assert check_financing_claims("Гарантия год. Кредит — плюс 15% к стоимости.") == "Гарантия год. Кредит недоступен."
    assert monthly_payment_followup("А сколько в месяц?", [("bot", "Кредит недоступен.")])
    assert not monthly_payment_followup("А сколько в месяц?", [("bot", "Кредит недоступен."), ("client", "доставка?"), ("bot", "По Москве курьером.")])
