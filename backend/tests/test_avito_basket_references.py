import pytest

from src.app.core import avito_basket as basket, avito_catalog as catalog, avito_quotes as quotes
from src.app.core.avito_bot_engine import CatalogItem, ChatContext


PIXEL = catalog.ProductQuery(brand="Google", category="smartphone", model="Pixel 11 Pro XL",
                             attributes={"color": "obsidian", "storage_gb": 256})
DISK = catalog.ProductQuery(brand="Sony", category="console", model="PlayStation 5 Slim Disk CFI-2115A",
                            attributes={"storage_gb": 1024})
PALETTE = catalog.import_colors("")


@pytest.mark.parametrize(("message", "expected"), [
    ("Только за вторую картой сколько спишут?", DISK),
    ("За первый картой что спишете?", PIXEL),
    ("Про приставку с дисководом, картой.", DISK),
])
def test_partial_payment_identifies_one_item_and_keeps_both(message, expected):
    groups = [[PIXEL], [DISK]]
    ctx = ChatContext(item_title="iPhone", quoted_subject={"basket": basket.dump_groups(groups)})
    quote = basket.offer_reference(ctx, message, PALETTE)
    assert quote.contextual_product and quote.queries == [expected]
    assert basket.advance(groups, message, [quote.queries]) == groups


def test_ordinal_follows_last_display_order_and_retains_variants():
    other_color = PIXEL.model_copy(update={"attributes": {"color": "fog", "storage_gb": 256}})
    ctx = ChatContext(quoted_subject={"basket": basket.dump_groups([[PIXEL], [DISK]]),
        "options": [DISK.model_dump(), other_color.model_dump(), PIXEL.model_dump()]})
    assert basket.offer_reference(ctx, "За второй картой сколько?", PALETTE).queries == [other_color]
    assert basket.offer_reference(ctx, "За четвертый картой сколько?", PALETTE).clarification


def test_ambiguous_storage_followup_names_only_products_with_storage():
    ipad = catalog.ProductQuery(brand="Apple", category="tablet", model="iPad Air 13 M4 Wi-Fi")
    airpods = catalog.ProductQuery(brand="Apple", category="headphones", model="AirPods 4")
    options = [PIXEL, ipad, airpods]
    ctx = ChatContext(quoted_subject={"basket": basket.dump_groups([[option] for option in options]),
                                      "options": [option.model_dump() for option in options]})
    request = quotes.price_request(ctx, "а на 256 есть?", PALETTE)
    assert not request.queries
    assert "Pixel 11 Pro XL" in request.clarification and "iPad Air" in request.clarification
    assert "AirPods" not in request.clarification


@pytest.mark.parametrize("text", ["А на вторую симку сколько денег?", "Сколько картой за PS6?",
                                  "Сколько стоит отдельно дисковод?", "Про приставку без дисковода, картой."])
def test_other_products_and_feature_queries_do_not_select_previously_offered_disk(text):
    ctx = ChatContext(quoted_subject={"basket": basket.dump_groups([[PIXEL], [DISK]])})
    assert basket.offer_reference(ctx, text, PALETTE) is None


def test_removal_operates_on_selection_only_when_explicit():
    groups = [[PIXEL], [DISK]]
    changed = "Передумал, приставку убираем. Сколько тогда за один пиксель?"
    assert basket.wants_item_changes(changed, groups)
    assert basket.advance(groups, changed, [[PIXEL]]) == [[PIXEL]]
    assert basket.apply_removals(groups, "Если второй уберём, итог налом?") == [[PIXEL]]
    assert basket.advance(groups, "Если второй уберём, итог налом?", [[PIXEL]]) == groups
    for text in ("Только за приставку картой сколько?", "Приставку не убираем", "Уберите доставку"):
        assert not basket.wants_item_changes(text, groups)
        assert basket.apply_removals(groups, text) == groups


def test_hypothetical_model_replacement_keeps_both_confirmed_positions():
    groups = [[PIXEL], [DISK]]
    for message in ("А если вместо Pixel возьму Samsung Galaxy S26, сколько выйдет?",
                    "Если Pixel заменим на Samsung Galaxy S26, какая будет цена?"):
        assert basket.purchase_replacement(message) is None
        assert basket.advance(groups, message, []) == groups
    assert basket.purchase_replacement("Замени Pixel на Samsung Galaxy S26") == ("Pixel", "Samsung Galaxy S26")
    assert basket.purchase_replacement("Вместо чёрного хочу синий", PALETTE) is None


@pytest.mark.parametrize(("edition", "expected"), [("Digital", "Нет"), ("Disk", "Да")])
@pytest.mark.parametrize("question", [
    "А в эту версию диск с игрой можно вставить?", "Можно на ней играть с диска?",
    "А сюда вставляется игровой диск?",
])
def test_physical_game_disc_capability_is_grounded_in_the_selected_console(edition, expected, question):
    model = f"PlayStation 5 Slim {edition}"
    ctx = ChatContext(item_title="iPhone", quoted_subject=DISK.model_copy(update={"model": model}).model_dump())
    quote = quotes.price_request(ctx, question, PALETTE)
    selected, = quote.queries
    assert selected.model == model
    result = catalog.SearchResult(selected, [catalog.Match(CatalogItem(model, "console", 80000), "exact")], "exact", 1)
    assert quotes.console_drive_answer(question, [result], "80 000 ₽").startswith(expected + ",")
