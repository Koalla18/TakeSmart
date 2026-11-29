from decimal import Decimal
from types import SimpleNamespace
from xml.etree import ElementTree

from src.app.api.routers.feed import MARKETING_FEEDS, _build_yml


def test_iphone_feed_selects_phones_and_not_accessories():
    rules = MARKETING_FEEDS["iphone18duo"][1]
    def matches(name):
        return any(rule.search(name) for rule in rules)

    for name in (
        "Смартфон Apple iPhone 18 Pro Черный, 256ГБ, eSim",
        "Смартфон Apple iPhone 18 Pro Max Серебристый, 512ГБ",
        "Смартфон Apple iPhone Duo, 512ГБ",
        "Смартфон Apple iPhone Duo 256ГБ, ночное небо (Night Sky), eSim",
        "Смартфон Apple iPhone Duo 256ГБ, белая звезда (Star White), eSim",
    ):
        assert matches(name)
    for name in ("Чехол для iPhone 18 Pro", "iPhone 17 Pro", "iPhone 18"):
        assert not matches(name)


def test_iphone_feed_yml_uses_catalog_price_and_availability():
    product = SimpleNamespace(
        id="test-1", slug="iphone-18-pro", name="Смартфон Apple iPhone 18 Pro 256ГБ",
        category=None, price=Decimal("120000"), discount_price=Decimal("115000"),
        stock_quantity=2, is_preorder=False, main_image_url=None, brand="Apple",
        model=None, short_description="", description="", warranty_months=None,
    )
    root = ElementTree.fromstring(_build_yml([product]))
    offer = root.find("./shop/offers/offer")
    assert offer is not None
    assert offer.get("id") == "test-1" and offer.get("available") == "true"
    assert offer.findtext("price") == "115000"
    assert offer.findtext("oldprice") == "120000"
    assert offer.findtext("url").endswith("/product/iphone-18-pro")
