from decimal import Decimal
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from src.app.core import avito_basket as basket, avito_bot_service as bot, avito_catalog as catalog, avito_quotes as quotes
from src.app.core.avito_bot_engine import CatalogItem, ChatContext, PiiMasker
from src.app.schemas.avito_bot import AvitoBotConfig


PIXEL = catalog.ProductQuery(brand="Google", category="smartphone", model="Google Pixel 11 Pro XL",
                             attributes={"storage_gb": 256, "color": "obsidian"})
PS = catalog.ProductQuery(brand="Sony", category="console", model="PlayStation 5 Slim Disk CFI-2115A",
                          attributes={"storage_gb": 1024})


def test_quote_of_one_item_does_not_clear_other_selection():
    groups = [[PIXEL], [PS]]
    active = basket.advance(groups, "А сам пиксель по карте сколько?", [[PIXEL]])
    assert active == groups
    assert basket.apply_removals(active, "только на цену посмотрю, приставку не убирай") == groups
    assert basket.apply_removals(active, "без самой приставки вернуть пиксель") == [[PIXEL]]
    assert basket.apply_removals(active, "плойку в итоге не беру а телефон за сколько") == [[PIXEL]]
    assert basket.apply_removals(active, "а плойку не беру тогда скок за пиксель?") == [[PIXEL]]
    assert basket.apply_removals(active, "плойка без дисковода?") == groups
    assert basket.apply_removals(active, "телефон без обмена") == groups
    assert basket.apply_removals(active, "только картой за Pixel") == groups
    assert basket.apply_removals(active, "Только за телефон по карте сколько?") == groups
    palette = catalog.import_colors("")
    assert basket.total_scope("итог за пиксель", groups, palette) == [[PIXEL]]
    assert basket.total_scope("цена за оба", groups, palette) == groups


def test_multiple_showings_of_the_same_sku_count_once():
    same = {"id": "pixel-black", "shown": True, "relation": "exact", "attributes": PIXEL.attributes,
            "model": PIXEL.model}
    original = {"query": PIXEL.model_dump(), "matches": [same]}
    alias = {"query": PIXEL.model_copy(update={"reference": "listing"}).model_dump(), "matches": [same]}
    assert basket.quoted_groups([original, alias], "а чёрный пиксель?") == [[PIXEL]]


def test_assign_payment_to_the_requested_item_without_guessing():
    groups = [[PIXEL], [PS]]
    assert basket.split_payment(groups, "Телефон наличными, а приставку картой") == ["наличными", "картой"]
    assert basket.split_payment(groups, "За первый картой, вторую налом") == ["картой", "наличными"]
    assert basket.split_payment(groups, "Пиксель переводом, приставку наличными") == ["переводом", "наличными"]
    assert basket.split_payment(groups, "Оба картой и наличными сколько?") is None
    assert basket.split_payment(groups, "Приставку картой, остальное либо картой либо налом") == ["", "картой"]


def test_split_total_never_moves_to_a_different_model():
    receipt = ("Google Pixel 11 Pro XL 12/256 ГБ — 82 990 ₽ без trade-in (картой — 96 268 ₽)\n"
               "PlayStation 5 Slim Disk CFI-2115A 1 ТБ — 78 990 ₽ без trade-in\n"
               "Итого при такой оплате без обмена — 175 258 ₽.")
    history = [("bot", receipt)]
    assert basket.previous_split_payment([[PIXEL], [PS]], history) == ["картой", "наличными"]
    other = PIXEL.model_copy(update={"model": "Google Pixel 11"})
    assert basket.previous_split_payment([[other], [PS]], history) is None


class BasketQuoteTests(IsolatedAsyncioTestCase):
    async def test_live_basket_item_prices_then_add_total_and_remove(self):
        prices = {PIXEL.model: 82990, PS.model: 78990}

        async def named(session, revision, text):
            words = catalog.product_words(text).split()
            return [q for name, q in (("pixel", PIXEL), ("playstation", PS)) if name in words]

        async def lookup(session, revision, q, **kwargs):
            product = next(p for p in (PIXEL, PS) if p.model == q.model)
            item = CatalogItem(q.model, product.category, prices[q.model], stock=1, key=q.model,
                               attributes={"catalog_model": q.model, "catalog_attributes": product.attributes})
            return catalog.SearchResult(q, [catalog.Match(item, "exact")], "exact", revision)

        ctx = ChatContext()

        async def turn(text):
            decision, _ = await bot.plan_chat_reply(None, AvitoBotConfig(), ctx, text, {}, greet=False)
            self.assertEqual(decision.action, "reply")
            self.assertIsNone(decision.order)
            ctx.history.extend([("client", text), ("bot", decision.text)])
            ctx.quoted_subject = decision.quoted_subject
            return decision.text

        with patch.object(catalog, "active_import", new=AsyncMock(return_value=7)), \
                patch.object(catalog, "exact_variant_title", new=AsyncMock(return_value=None)), \
                patch.object(catalog, "models_in_text", new=named), patch.object(catalog, "search", new=lookup), \
                patch.object(bot, "active_rules", new=AsyncMock(return_value=[])):
            each = await turn("Здрасьте. Беру чёрный Pixel 11 Pro XL 12/256 и PS5 Slim с дисководом. Сколько за каждый?")
            self.assertIn("82 990 ₽", each)
            self.assertIn("78 990 ₽", each)
            self.assertNotIn("Итого", each)
            ctx = ChatContext()
            self.assertIn("82 990 ₽", await turn("Сколько стоит Pixel 11 Pro XL 12/256 Obsidian?"))
            second = await turn("И плейстшен нужна с дисками, сколько она отдельно?")
            self.assertIn("78 990 ₽", second)
            self.assertNotIn("82 990", second)
            self.assertIn("161 980 ₽", await turn("Две позиции вместе, без трейдина и за нал сколько?"))
            phone = await turn("Плойку в итоге не беру, а телефон за сколько?")
            self.assertIn("82 990 ₽", phone)
            self.assertNotIn("PlayStation", phone)
            self.assertEqual([g[0]["model"] for g in ctx.quoted_subject["basket"]], [PIXEL.model])
            self.assertIn("78 990 ₽", await turn("И плейстшен нужна с дисками"))
            self.assertIn("82 990 ₽", await turn("Плойку в итоге не беру"))
            remaining = await turn("Итого за оставшееся наличкой?")
            self.assertEqual(remaining.count("82 990 ₽"), 1)
            self.assertIn("наличными", remaining)
            self.assertNotIn("78 990 ₽", remaining)

    async def test_single_remaining_item_quotes_each_payment_once_and_keeps_searchable_title(self):
        for model, category in (("PlayStation 5 Slim", "console"), ("iPad Air", "tablet"), ("Dyson HS08", "haircare")):
            with self.subTest(model=model):
                query = catalog.ProductQuery(model=model, category=category)
                item = CatalogItem(model, category, 50000, stock=1)
                result = catalog.SearchResult(query, [catalog.Match(item, "exact")], "exact", 7)
                with patch.object(catalog, "search", new=AsyncMock(return_value=result)):
                    reply, _ = await basket.quote_total(
                        None, 7, [[query]], catalog.import_colors(""), Decimal("16"), 15000,
                        include_cash=True, transfer_terms="Переводом +3%.", trade_device="iPhone 14",
                        remaining_item=True,
                    )
                self.assertTrue(reply.startswith(f"Остаётся {model} — "))
                for amount in ("50 000", "58 000", "51 500", "35 000", "43 000", "36 500"):
                    self.assertEqual(reply.count(f"{amount} ₽"), 1)
                offered = quotes._SENT_PRICE.fullmatch(reply.splitlines()[0])
                self.assertEqual(offered["title"], model)
                self.assertEqual(offered["card"].strip(), "58 000")

    async def test_color_difference_checks_current_prices_and_matching_configuration(self):
        ctx = ChatContext(history=[
            ("bot", "MacBook Pro 14 M5 24/1 ТБ, Silver — 210 000 ₽ без trade-in"),
            ("client", "А чёрный?"),
            ("bot", "MacBook Pro 14 M5 24/1 ТБ, Black — 190 000 ₽ без trade-in"),
        ])
        question = "То есть между цветами есть разница? Какая в рублях?"
        available = {"black": 194990, "silver": 209990}
        specs = {"storage_gb": 1024, "ram_gb": 24}
        variants = {"black": [specs], "silver": [specs]}

        async def lookup(session, revision, q, **kwargs):
            color = q.attributes["color"]
            self.assertFalse(kwargs["allow_other_models"])
            self.assertEqual(q.attributes, {**specs, "color": color})
            if color not in available:
                return catalog.SearchResult(q, [], "unavailable", revision)
            matches = [catalog.Match(CatalogItem(
                q.model, q.category, available[color], stock=1, key=f"{color}-{i}",
                attributes={"catalog_model": q.model, "model_id": 3, "color": color,
                            "catalog_attributes": {**attrs, "color": color}}), "exact")
                for i, attrs in enumerate(variants[color])]
            return catalog.SearchResult(q, matches, "exact", revision)

        with patch.object(catalog, "active_import", new=AsyncMock(return_value=7)), patch.object(catalog, "search", new=lookup):
            decision, _ = await bot.plan_chat_reply(None, AvitoBotConfig(), ctx, question, {}, greet=False)
            self.assertIn("Разница наличными — 15 000 ₽", decision.text)
            self.assertIn("194 990 ₽", decision.text)
            self.assertIn("209 990 ₽", decision.text)
            card, _ = await bot.plan_chat_reply(None, AvitoBotConfig(), ctx,
                                                "Какая разница в цене между цветами при оплате картой?", {}, greet=False)
            self.assertIn("Разница картой — 17 400 ₽", card.text)
            variants["silver"] = [{**specs, "region": "jp"}]
            different, _ = await bot.plan_chat_reply(None, AvitoBotConfig(), ctx, question, {}, greet=False)
            self.assertNotIn("₽", different.text)
            variants["silver"].append(specs)
            ambiguous, _ = await bot.plan_chat_reply(None, AvitoBotConfig(), ctx, question, {}, greet=False)
            self.assertNotIn("₽", ambiguous.text)
            available.pop("black")
            missing, _ = await bot.plan_chat_reply(None, AvitoBotConfig(), ctx, question, {}, greet=False)
            self.assertNotIn("₽", missing.text)

    async def test_subtotals_use_each_current_row_and_round_before_adding(self):
        # Reimport between turns: callers must not reuse a cached (or advertised) unit price.
        prices = {PIXEL.model: 82990, PS.model: 78990}

        async def lookup(session, revision, q, **kwargs):
            self.assertEqual(revision, 7)
            self.assertIsNone(q.model_id)
            item = CatalogItem(q.model, q.category, prices[q.model], stock=1)
            return catalog.SearchResult(q, [catalog.Match(item, "exact")], "exact", revision)

        groups = [[PIXEL.model_copy(update={"model_id": 98765})], [PS]]
        with patch.object(catalog, "search", new=lookup):
            async def total():
                return (await basket.quote_total(None, 7, groups, catalog.import_colors(""), Decimal("16"), 15000,
                        include_cash=True, transfer_terms="Оплата переводом +3% к стоимости."))[0]
            first = await total()
            for amount in ("161 980", "146 980", "187 896", "172 896", "166 840"):
                self.assertIn(amount, first)
            prices[PIXEL.model] = 84000
            self.assertIn("162 990", await total())
            mixed, _ = await basket.quote_total(None, 7, groups, catalog.import_colors(""), Decimal("16"), None,
                                                 methods=["картой", "переводом"], transfer_terms="Переводом +5%.")
            self.assertIn("переводом — 82 940 ₽", mixed)
            self.assertIn("180 380 ₽", mixed)
            no_rate, _ = await basket.quote_total(None, 7, groups, catalog.import_colors(""), None, None,
                                                   methods=["наличными", "переводом"])
            self.assertNotIn("Итого", no_rate)

    async def test_alternatives_and_unavailable_sku_do_not_form_subtotal(self):
        alternate = PS.model_copy(update={"model": "PlayStation 5 Slim Digital"})
        out, _ = await basket.quote_total(None, None, [[PS, alternate]], catalog.import_colors(""), None, 15000)
        self.assertIn("PlayStation 5 Slim Digital", out)
        self.assertNotIn("Итого", out)
        self.assertNotIn("15 000", out)
        missing = catalog.SearchResult(PIXEL, [], "unavailable", 8)
        with patch.object(catalog, "search", new=AsyncMock(return_value=missing)):
            out, _ = await basket.quote_total(None, 8, [[PIXEL]], catalog.import_colors(""), None, None)
        self.assertIn("недоступ", out)
        self.assertNotIn("Итого", out)

    async def test_model_can_reference_catalog_choices_but_cannot_override_a_new_product(self):
        ctx = ChatContext("iPhone Air", None, None, [], {"basket": basket.dump_groups([[PIXEL], [PS]])})
        cfg = AvitoBotConfig()
        async def extract(payload, text):
            with patch.object(bot, "llm_call", new=AsyncMock(return_value=payload)):
                return await bot.extract_search_intent(cfg, ctx, text, PiiMasker(None))
        response = '{"price_requested":true,"offer_refs":[2],"queries":[]}'
        resolved = await extract(response, "А та, в которую диски вставлять, почём?")
        self.assertEqual([q.model for q in resolved.queries], [PS.model])
        wrong_brand = await extract(response, "Хочу Samsung")
        self.assertFalse(wrong_brand.offer_refs)
        invalid = await extract('{"price_requested":true,"offer_refs":[20],"queries":[]}', "та вторая")
        self.assertFalse(invalid.queries)
        explicit = await extract('{"price_requested":true,"offer_refs":[2],"queries":[{"model":"iPad Air"}]}', "а iPad?")
        self.assertEqual([q.model for q in explicit.queries], ["iPad Air"])
        self.assertFalse(explicit.offer_refs)
