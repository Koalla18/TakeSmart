from decimal import Decimal
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from src.app.core import avito_basket as basket, avito_bot_service as bot, avito_catalog as catalog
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
    assert basket.apply_removals(active, "плойка без дисковода?") == groups
    assert basket.apply_removals(active, "телефон без обмена") == groups
    assert basket.apply_removals(active, "только картой за Pixel") == groups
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
