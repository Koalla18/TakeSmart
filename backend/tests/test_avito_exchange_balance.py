from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from src.app.core import avito_basket as basket, avito_bot_service as bot, avito_catalog as catalog
from src.app.core.avito_bot_engine import CatalogItem, ChatContext, DEFAULT_TRADE_IN_PRICES
from src.app.schemas.avito_bot import AvitoBotConfig


class ExchangeBalanceTests(IsolatedAsyncioTestCase):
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
