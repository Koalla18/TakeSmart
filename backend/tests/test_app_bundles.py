"""Catalog and admin contracts with isolated settings, no real orders."""
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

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
                     name="Банки", price=1200, published=False), **changes)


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
    app.dependency_overrides[get_current_admin] = lambda: "test"
    yield TestClient(app)
    assert store["installs_config"] == {"menu_link": False, "storefront_enabled": False}


def test_read_only_without_auth(client):
    client.app.dependency_overrides.clear()
    assert client.get(ADMIN).status_code in {401, 403}
    assert client.put(ADMIN, json={"bundles": [], "revision": 0}).status_code in {401, 403}
    result = client.get(BASE).json()
    assert result["bundles"] == [] and result["unit_price"] == 500
    assert "revision" not in result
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
    assert client.get(BASE).json()["bundles"] == [published]
    assert client.put(ADMIN, json={"revision": 2, "bundles": [draft]}).status_code == 200
    assert client.get(BASE).json()["bundles"] == []
    assert client.put(ADMIN, json={"revision": 3, "bundles": []}).status_code == 200
    assert not client.get(ADMIN).json()["bundles"]


@pytest.mark.parametrize("changes", [
    {"name": " "}, {"price": 0}, {"price": -5}, {"price": 1.5}, {"price": 1500}, {"price": True},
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
async def test_public_apps_does_not_match_staff_pwa(client, anyio_backend):
    assert (await seo._build("/apps", {})).title.startswith("Скачать приложения")
    assert "noindex" in (await seo._build("/app", {})).robots
