import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from src.app.core import avito_bot_service as service
from src.app.core import avito_listing_price as ad
from src.app.core.avito_bot_engine import CatalogItem, ChatContext
from src.app.core.avito_catalog import Match, ProductQuery, SearchIntent, SearchResult
from src.app.schemas.avito_bot import AvitoBotConfig


TITLE = "iPhone 18 Pro Max, 256 ГБ, eSIM"
POLICY = ("Цена в объявлении на Авито — это максимальная сумма доплаты при сдаче старого устройства "
          "по программе trade-in, а не розничная цена. Розничная цена без trade-in обычно выше.")


@pytest.mark.parametrize(("policy", "applies"), [
    (POLICY, True),
    ("Цена в объявлении указана с учётом трейд-ина.", True),
    ("Цена в объявлении указана без трейд-ина.", False),
    ("Цена в объявлении не учитывает трейд-ин.", False),
    ("Цена в объявлении указана без учёта трейд-ина.", False),
    ("Цена в объявлении НЕ действует при трейд-ине по некоторым позициям.", None),
    ("Цена в объявлении может быть указана с учётом трейд-ина.", None),
    ("Цена в объявлении указана с учётом трейд-ина только для отдельных товаров.", None),
    ("Трейд-ин принимаем, для оценки нужно знать модель.", None),
    ("Цену в объявлении спрашивают часто. Мы принимаем планшеты в трейд-ин.", None),
    ("Персональная доплата за трейд-ин зависит от модели.", None),
    ("Цена в объявлении с учётом трейд-ина. Цена в объявлении указана без трейд-ина.", None),
])
def test_policy_requires_explicit_listing_terms(policy, applies):
    assert ad.price_policy(policy, TITLE, False) is applies


def test_item_policy_has_priority():
    assert ad.price_policy(POLICY, TITLE + " — цена без трейд-ина", False) is False
    assert ad.price_policy("", None, True) is True
    assert ad.price_policy("", TITLE + ", с учетом трейд-ина", False) is True


@pytest.mark.parametrize("buyer", [
    "Здравствуйте,цена с трейд ином указана?", "В объявлении цена с учётом трейд-ина?",
    "Указана цена с трейд-ином?", "Цена уже с трейд-ином в объявлении?",
])
def test_advertised_trade_price_is_not_an_appraisal_request(buyer):
    config = AvitoBotConfig(knowledge=POLICY)
    decision, packets = asyncio.run(service.plan_chat_reply(None, config, ChatContext(TITLE), buyer, {}))
    assert decision.action == "reply" and len(packets) == 1
    text = packets[0].text
    assert "Да, цена в объявлении действует при сдаче устройства" in text
    assert text.lower().count("цена в объявлении действует") == 1
    assert "напишите" not in text.lower() and "?" not in text


@pytest.mark.parametrize("extra", ["", ". И можно в рассрочку?"])
def test_listing_objection_fetches_the_current_selected_retail_price(extra):
    query = ProductQuery(model="iPhone 18 Pro Max", attributes={"storage_gb": 256, "color": "burgundy"})
    result = SearchResult(query, [Match(CatalogItem("iPhone 18 Pro Max 256 Burgundy", "smartphone", 120990), "exact")], "exact")
    ctx = ChatContext(TITLE, "119990", quoted_subject=query.model_dump(exclude_none=True))
    lookup = AsyncMock(return_value=service.CatalogContext(SearchIntent(queries=[query]), [result]))
    with patch.object(service, "quote_product", lookup):
        decision = asyncio.run(service.decide(None, AvitoBotConfig(knowledge=POLICY), ctx, "На объявлении 119.990" + extra, {}))
    assert lookup.call_args.args[3] == "Сколько стоит наличными?"
    assert decision.price_reply and decision.search
    assert decision.text.count("119 990 ₽") == decision.text.count("120 990 ₽") == 1
    assert "Burgundy" in decision.text and "?" not in decision.text
    assert "напишите" not in decision.text.lower()
    if extra:
        assert "рассрочка недоступна" in decision.text.lower()


def test_other_discussed_product_cannot_replace_the_listing():
    ctx = ChatContext(TITLE, "119990", quoted_subject={"model": "Apple Watch"})
    lookup = AsyncMock(return_value=service.CatalogContext(SearchIntent(queries=[]), []))
    with patch.object(service, "quote_product", lookup):
        answer = asyncio.run(service.decide(None, AvitoBotConfig(), ctx, "В объявлении 99.000 ₽", {})).text
    assert "из объявления" in lookup.call_args.args[3]
    assert "119 990 ₽" in answer and "99 000" not in answer
    assert "не могу подтвердить" in answer


def test_additional_question_goes_through_normal_business_rules():
    ctx = ChatContext(TITLE, "119990")
    answer = asyncio.run(service.decide(None, AvitoBotConfig(knowledge=POLICY), ctx,
                                        "Цена с трейд ином указана? И можно в рассрочку?", {}))
    assert answer.action == "reply" and "Да, цена в объявлении" in answer.text
    assert "рассрочка недоступна" in answer.text.lower() and "напишите" not in answer.text.lower()


def test_real_appraisals_and_previously_quoted_prices_still_use_their_own_routes():
    assert ad.inquiry("Подбираю синий iPhone 17 на 256. Цена без обмена?", first_turn=True) is None
    assert ad.inquiry("Цена без обмена?", first_turn=True) is None
    assert ad.inquiry("Мой айфон 15 сдам, сколько стоит с трейд-ином?", first_turn=True) is None
    assert ad.inquiry("Цена с трейд-ином?", first_turn=False) is None
    assert ad.inquiry("А в объявлении 256 ГБ?", first_turn=True) is None
    requested = ad.inquiry("Цена в объявлении без трейд-ина? И можно сдать свой iPhone 13?", first_turn=False)
    assert requested.with_exchange is False and "свой iPhone 13?" in requested.remainder
    assert ad.explain(requested, True, None).startswith("Нет,")
    assert ad.explain(requested, False, None).startswith("Да,")
