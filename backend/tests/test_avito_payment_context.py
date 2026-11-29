from src.app.core.avito_bot_engine import ChatContext
from src.app.core.avito_quotes import asks_card, bargaining, payment_only, price_request, separate_trade_in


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
    reply = present_exact_quote(results, prices, variant_choice=False, ask=True)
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
