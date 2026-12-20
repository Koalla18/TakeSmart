"""Catalog and admin contracts with isolated settings, no real orders."""
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.app import create_app
from src.app.api.admin.endpoints import get_current_admin
from src.app.api.routers import app_bundles as api
from src.app.api.routers import seo

BASE = "/api/v1/settings/app-bundles"
ADMIN = BASE + "/admin"


def sample(**changes):
    return dict(dict(id=str(uuid4()), app_ids=["online", "strata12", "1advance"],
                     name="Банки", price=1200, published=False, theme="gold", banner=None), **changes)


@pytest.fixture
def client(monkeypatch):
    store = {"installs_config": {"menu_link": False, "storefront_enabled": False}}
    uow = MagicMock()
    uow.__aenter__.return_value = uow
    uow.site_settings.get = AsyncMock(side_effect=store.get)
    uow.site_settings.set = AsyncMock(side_effect=store.__setitem__)
    uow.site_settings.session.execute = AsyncMock()
    uow.categories.get_active = AsyncMock(return_value=[])
    uow.commit = AsyncMock()
    monkeypatch.setattr(api, "UnitOfWork", lambda: uow)
    monkeypatch.setattr(seo, "UnitOfWork", lambda: uow)
    app = create_app()
    monkeypatch.setenv("APPDOSTUP_OWNER", "owner")
    app.dependency_overrides[get_current_admin] = lambda: SimpleNamespace(username="owner")
    yield TestClient(app)
    assert store["installs_config"] == {"menu_link": False, "storefront_enabled": False}


def test_unlisted_storefront_does_not_grant_owner_access(client):
    client.app.dependency_overrides.clear()
    assert client.get(ADMIN).status_code in {401, 403}
    assert client.put(ADMIN, json={"bundles": [], "revision": 0}).status_code in {401, 403}
    assert client.get(BASE).status_code == 200
    assert client.get(BASE + "/owner").status_code in {401, 403}
    client.app.dependency_overrides[get_current_admin] = lambda: SimpleNamespace(username="staff")
    assert client.get(BASE).status_code == 200
    assert client.get(BASE + "/owner").status_code == client.get(ADMIN).status_code == 403
    assert client.put(ADMIN, json={"bundles": [], "revision": 0}).status_code == 403


def test_unlisted_catalog(client):
    assert client.get(BASE + "/owner").json() == {"owner": True}
    client.app.dependency_overrides.clear()
    assert "noindex" in client.get(BASE).headers["x-robots-tag"]
    assert "no-store" in client.get(BASE).headers["cache-control"]
    result = client.get(BASE).json()
    assert result["bundles"] == [] and result["unit_price"] == 500
    assert set(result) == {"unit_price", "bundles", "apps"}
    assert len(result["apps"]) == len(api.APPS)
    assert {a["id"] for a in result["apps"]} >= {"online", "strata12", "vk_ole", "wildberries"}


def test_lifecycle_and_stale_edits(client):
    draft = sample()
    created = client.put(ADMIN, json={"revision": 0, "bundles": [draft]})
    assert created.status_code == 200 and created.json()["revision"] == 1
    assert client.get(ADMIN).json()["bundles"] == [draft]
    assert client.get(BASE).json()["bundles"] == []
    published = {**draft, "price": 990, "published": True}
    assert client.put(ADMIN, json={"revision": 1, "bundles": [published, sample()]}).status_code == 200
    assert client.put(ADMIN, json={"revision": 1, "bundles": []}).status_code == 409
    admin = client.app.dependency_overrides.pop(get_current_admin)
    assert client.get(BASE).json()["bundles"] == [published]
    client.app.dependency_overrides[get_current_admin] = admin
    assert client.put(ADMIN, json={"revision": 2, "bundles": [draft]}).status_code == 200
    assert client.get(BASE).json()["bundles"] == []
    assert client.put(ADMIN, json={"revision": 3, "bundles": []}).status_code == 200
    assert not client.get(ADMIN).json()["bundles"]


@pytest.mark.parametrize("changes", [
    {"theme": "unknown"}, {"banner": "data:image/svg+xml;base64,PHN2Zy8+"},
    {"banner": "data:image/jpeg;base64,dGVzdA=="}, {"name": " "}, {"price": 0}, {"price": -5}, {"price": 1.5}, {"price": 1500}, {"price": True},
    {"app_ids": ["online"]}, {"app_ids": ["online", "online"]},
    {"app_ids": ["online", "private-app"]}, {"published": 1}, {"staff_note": "x"},
])
def test_invalid_bundle(changes):
    with pytest.raises(ValueError):
        api.Bundle.model_validate(sample(**changes))


def test_no_ambiguous_live_price(client):
    body = {"revision": 0, "bundles": [sample(published=True), sample(published=True, price=1300)]}
    assert client.put(ADMIN, json=body).status_code == 422
    assert client.get(BASE).json()["bundles"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_noindex_apps_and_staff_pwa(client, anyio_backend):
    assert "noindex" in (await seo._build("/apps", {})).robots
    assert "noindex" in (await seo._build("/app", {})).robots


def test_promo_checkout_and_privacy(client):
    pack = sample(published=True)
    promo = dict(code="Зима10", value=10, kind="percent", enabled=True)
    update = {"revision": 0, "bundles": [pack], "promos": [promo]}
    assert client.put(ADMIN, json=update).json()["promos"][0]["code"] == "ЗИМА10"
    # An old tab editing bundles must not wipe codes.
    assert client.put(ADMIN, json={"revision": 1, "bundles": [pack]}).json()["promos"]
    assert client.put(ADMIN, json=update).status_code == 409
    client.app.dependency_overrides.clear()
    assert "promos" not in client.get(BASE).json()
    assert client.put(ADMIN, json=update).status_code in (401, 403)
    cart = dict(code=" зима10 ", singles=["vk_ole"], packs=[pack["id"]])
    reply = client.post(BASE + "/promo", json=cart)
    assert reply.headers["cache-control"] == "no-store"
    assert reply.json() == dict(code="ЗИМА10", subtotal=1700, discount=170, total=1530)
    assert client.post(BASE + "/promo", json={**cart, "discount": 1700}).status_code == 422
    for items in ({"singles": ["online"]}, {"singles": ["unknown"]}, {"singles": ["vk_ole"] * 2},
                  {"packs": [pack["id"]] * 2}, {"packs": [str(uuid4())]}, {"packs": [], "singles": []}):
        assert client.post(BASE + "/promo", json={**cart, **items}).status_code == 409


def test_fixed_promo_and_disabled_codes(client):
    draft = sample()
    promo = dict(code="Sale", value=150, kind="rub", enabled=True)
    body = dict(revision=0, bundles=[draft], promos=[promo])
    for invalid in ([promo, {**promo, "code": " SALE "}], [{**promo, "kind": "percent"}],
                    [{**promo, "value": 0}], [{**promo, "code": "!"}]):
        assert client.put(ADMIN, json={**body, "promos": invalid}).status_code == 422
    assert client.put(ADMIN, json=body).status_code == 200
    cart = dict(code="sale", singles=["online"], packs=[])
    assert client.post(BASE + "/promo", json=cart).json()["total"] == 350
    assert client.post(BASE + "/promo", json={**cart, "singles": [], "packs": [draft["id"]]}).status_code == 409
    promo["value"] = 700
    assert client.put(ADMIN, json={**body, "revision": 1}).status_code == 200
    assert client.post(BASE + "/promo", json=cart).json()["total"] == 0
    promo["enabled"] = False
    assert client.put(ADMIN, json={**body, "revision": 2}).status_code == 200
    assert client.post(BASE + "/promo", json=cart).status_code == 400
    assert client.post(BASE + "/promo", json={**cart, "code": "unknown"}).status_code == 400


def test_unpaid_draft_owner_verification(client, monkeypatch):
    pack = sample(published=True)
    promo = dict(code="Лето10", kind="percent", value=10, enabled=True)
    update = dict(revision=0, bundles=[pack], promos=[promo])
    assert client.put(ADMIN, json=update).status_code == 200
    owner = client.app.dependency_overrides.pop(get_current_admin)
    body = dict(singles=["vk_ole"], packs=[pack["id"]], promo={"code": "лето10"})
    for field in ("price", "total", "discount", "paid", "links", "status"):
        assert client.post(BASE + "/drafts", json={**body, field: 1}).status_code == 422
    assert client.post(BASE + "/drafts", json={**body, "promo": {"code": "xXx"}}).status_code == 400
    assert client.post(BASE + "/drafts", json={**body, "singles": ["online"]}).status_code == 409
    res = client.post(BASE + "/drafts", json=body)
    assert res.status_code == 200 and "no-store" in res.headers["cache-control"]
    draft = res.json()
    assert draft["total"] == 1530 and draft["discount"] == 170 and draft["status"] == "unpaid"
    assert draft["lines"][0]["name"] == pack["name"] and len(draft["lines"][0]["apps"]) == 3
    assert draft["lines"][1]["price"] == 500 and "links" not in draft
    path = BASE + "/drafts/" + draft["number"]
    assert client.get(path).status_code in {401, 403}
    client.app.dependency_overrides[get_current_admin] = lambda: SimpleNamespace(username="staff")
    assert client.get(path).status_code == 403
    client.app.dependency_overrides[get_current_admin] = owner
    lookup = client.get(path)
    assert lookup.json() == {**draft, "current": True}
    assert "no-store" in lookup.headers["cache-control"]
    assert client.get(BASE + "/drafts/UNKNOWN").status_code == 404
    assert client.put(ADMIN, json={**update, "revision": 1, "promos": []}).status_code == 200
    assert client.get(path).json() == {**draft, "current": False}
    assert client.post(BASE + "/drafts", json=body).status_code == 400
    monkeypatch.setattr(api, "time", lambda: draft["created_at"] + 86401)
    assert client.get(path).status_code == 404


def test_standard_draft_and_limits(client, monkeypatch):
    monkeypatch.setattr(api, "time", lambda: 1000)
    cart = dict(singles=["online"], packs=[])
    for _ in range(8):
        receipt = client.post(BASE + "/drafts", json=cart).json()
        assert receipt["total"] == 500 and receipt["discount"] == 0
    assert client.post(BASE + "/drafts", json=cart).status_code == 429
    monkeypatch.setattr(api, "time", lambda: 1061)
    assert client.post(BASE + "/drafts", json=cart).status_code == 200


def test_promo_limit_shared_with_drafts(client, monkeypatch):
    monkeypatch.setattr(api, "time", lambda: 1000)
    cart = dict(singles=["online"], packs=[])
    for _ in range(12):
        assert client.post(BASE + "/promo", json={**cart, "code": "EXAMPLE"}).status_code == 400
    limited = client.post(BASE + "/drafts", json={**cart, "promo": {"code": "EXAMPLE"}})
    assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
    assert client.post(BASE + "/drafts", json=cart).status_code == 200
    monkeypatch.setattr(api, "time", lambda: 1061)
    assert client.post(BASE + "/promo", json={**cart, "code": "EXAMPLE"}).status_code == 400
