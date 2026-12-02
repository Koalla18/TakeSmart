from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from src.app.core import avito_basket as basket, avito_bot_service as bot, avito_catalog as catalog, avito_quotes as quotes
from src.app.core.avito_bot_engine import CatalogItem, ChatContext, DEFAULT_TRADE_IN_PRICES
from src.app.schemas.avito_bot import AvitoBotConfig


class ExchangeBalanceTests(IsolatedAsyncioTestCase):
    def test_seller_estimate_after_mixed_request_does_not_select_offered_model(self):
        ctx = ChatContext(history=[
            ("client", "Сколько стоит синий iPhone 17 на 256? Сдам свой iPhone 14 на 128."),
            ("bot", "Предварительная оценка iPhone 14 на 128 ГБ — до 15 000 ₽."),
        ])
        subject, _ = quotes.conversation_subject(ctx)
        self.assertEqual(subject.model, "iPhone 17")
        self.assertEqual(subject.attributes["storage_gb"], 256)

    async def test_trade_estimate_never_becomes_the_purchased_iphone(self):
        ctx = ChatContext(history=[
            ("client", "Сколько стоит синий iPhone 17 на 256?"),
            ("bot", "iPhone 17 256 ГБ Blue — 75 990 ₽ без trade-in"),
        ])
        cfg = AvitoBotConfig(trade_in_prices=DEFAULT_TRADE_IN_PRICES)
        for question, expected in (
            ("Можно к покупке сдать свой айфон 14 на 128?", "состояние устройства"),
            ("АКБ 99, стекло родное, всё работает, не вскрывался", "до 15 000 ₽"),
            ("А заранее гарантируете, что ровно 15 тысяч дадите?", "гарантировать сумму нельзя"),
            ("Если батарея всё-таки 89, мне цену покупки телефона сменят?", "Розничная цена покупки останется прежней"),
        ):
            decision, _ = await bot.plan_chat_reply(None, cfg, ctx, question, {}, greet=False)
            self.assertIn(expected, decision.text)
            self.assertFalse(decision.price_reply)
            self.assertIsNone(decision.quoted_subject)
            ctx.history.extend([("client", question), ("bot", decision.text)])
            subject, _ = quotes.conversation_subject(ctx)
            self.assertEqual(subject.model, "iPhone 17")
            self.assertEqual(subject.attributes["storage_gb"], 256)
        cash_question = "А если вообще не менять свой, сколько синий iPhone 17 256 за нал?"
        item = CatalogItem("iPhone 17 256 ГБ Blue", "smartphone", 75990, key="17")

        async def search(session, import_id, query, **kwargs):
            self.assertEqual(query.model, "iPhone 17")
            self.assertEqual(query.attributes["storage_gb"], 256)
            self.assertIn(query.attributes["color"], {"blue", "синий"})
            return catalog.SearchResult(query, [catalog.Match(item, "exact")], "exact", 7)

        with patch.object(bot, "active_rules", new=AsyncMock(return_value=[])), \
                patch.object(catalog, "exact_variant_title", new=AsyncMock(return_value=None)), \
                patch.object(catalog, "active_import", new=AsyncMock(return_value=7)), \
                patch.object(catalog, "search", side_effect=search):
            decision, _ = await bot.plan_chat_reply(None, cfg, ctx, cash_question, {}, greet=False)
        self.assertIn("75 990 ₽", decision.text)
        self.assertNotIn("15 000", decision.text)
        self.assertEqual(decision.quoted_subject["model"], "iPhone 17")

    async def test_explicitly_offered_phone_and_condition_apply_only_to_exchange_credit(self):
        purchase = catalog.ProductQuery(brand="Apple", category="smartphone", model="iPhone 17",
                                        attributes={"storage_gb": 256, "color": "blue"})
        ctx = ChatContext(quoted_subject={"basket": basket.dump_groups([[purchase]])}, history=[
            ("client", "Цена iPhone 17 256 синий?"), ("bot", "iPhone 17 256 ГБ Blue — 75 990 ₽ без trade-in"),
        ])
        cfg = AvitoBotConfig(trade_in_prices=DEFAULT_TRADE_IN_PRICES)
        for question in ("Старый iPhone 14 на 128 я сдаю, а не покупаю. Почем возьмете?",
                         "У него 99% акб и без ремонтов, корпус целый"):
            decision, _ = await bot.plan_chat_reply(None, cfg, ctx, question, {}, greet=False)
            self.assertIn("iPhone 14 на 128 ГБ", decision.text)
            self.assertIn("до 15 000 ₽", decision.text)
            self.assertFalse(decision.price_reply)
            self.assertIsNone(decision.quoted_subject)
            ctx.history.extend([("client", question), ("bot", decision.text)])
        self.assertIn("после осмотра", decision.text)
        item = CatalogItem("iPhone 17 256 ГБ Blue", purchase.category, 75990, key="17")
        result = catalog.SearchResult(purchase, [catalog.Match(item, "exact")], "exact", 7)
        with patch.object(catalog, "active_import", new=AsyncMock(return_value=7)), \
                patch.object(catalog, "search", new=AsyncMock(return_value=result)) as search:
            decision, _ = await bot.plan_chat_reply(None, cfg, ctx, "Сколько доплатить за iPhone 17 при максимальной оценке?",
                                                   {}, greet=False)
        self.assertEqual(search.await_args.args[2], purchase)
        self.assertIn("за ваш iPhone 14 на 128 ГБ", decision.text)
        self.assertIn("наличными — от 60 990 ₽", decision.text)
        self.assertIn("после осмотра", decision.text)

    async def test_recompute_balance_from_current_quote_and_latest_offered_phone(self):
        pixel = catalog.ProductQuery(brand="Google", category="smartphone", model="Google Pixel 11 Pro XL",
                                     attributes={"storage_gb": 256, "color": "obsidian"})
        ctx = ChatContext(item_title="iPhone Air", quoted_subject={"basket": basket.dump_groups([[pixel]])},
                          history=[("client", "Хочу чёрный Pixel и сдать iPhone 14 на 128. Аккум 99%, стекло родное."),
                                   ("bot", "За iPhone 14 предварительно до 15 000 ₽.")])
        cfg = AvitoBotConfig(trade_in_prices=DEFAULT_TRADE_IN_PRICES)
        item = CatalogItem(pixel.model, pixel.category, 82990, key="pixel")
        result = catalog.SearchResult(pixel, [catalog.Match(item, "exact")], "exact", 7)
        question = "Сколько мне тогда добавить за пиксель налом, если оцените по максимуму?"
        with patch.object(catalog, "active_import", new=AsyncMock(return_value=7)), \
                patch.object(catalog, "search", new=AsyncMock(return_value=result)):
            decision, _ = await bot.plan_chat_reply(None, cfg, ctx, question, {}, greet=False)
            self.assertIn("наличными — от 67 990 ₽", decision.text)
            self.assertIn("после осмотра", decision.text)
            ctx.history.append(("client", "Вместо него сдам iPhone 13 128 ГБ, акб 94%."))
            decision, _ = await bot.plan_chat_reply(None, cfg, ctx, "Сколько мне надо докинуть картой?", {}, greet=False)
            self.assertIn("картой — от 83 268 ₽", decision.text)
            self.assertNotIn("iPhone 14", decision.text)

    def test_top_up_is_not_a_request_to_add_an_item_or_pay_a_shipping_fee(self):
        for text in ("Сколько добавить за доставку?", "Сколько добавить в корзину?", "Добавь ещё приставку"):
            self.assertFalse(basket.asks_balance_due(text))
        self.assertFalse(basket.wants_exchange("Без обмена, сколько надо тогда добавить?"))
