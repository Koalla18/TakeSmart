from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src.app import create_app
from src.app.api.admin.endpoints import get_current_admin
from src.app.api.routers import appdostup as partner

BASE = "/api/v1/settings/app-bundles/partner"


@pytest.fixture
def client(monkeypatch):
    app = create_app()
    app.dependency_overrides[get_current_admin] = lambda: SimpleNamespace(username="owner")
    monkeypatch.setenv("APPDOSTUP_OWNER", "owner")
    monkeypatch.setenv("APPDOSTUP_API_KEY", "dummy")
    monkeypatch.setattr(partner, "reserve", AsyncMock())
    yield TestClient(app)


@pytest.fixture
def upstream(monkeypatch):
    calls = MagicMock()
    calls.get = AsyncMock()
    calls.post = AsyncMock()
    ctx = MagicMock()
    ctx.__aenter__.return_value = calls
    monkeypatch.setattr(partner.httpx, "AsyncClient", MagicMock(return_value=ctx))
    return calls


def payload():
    return {"apps": ["VK", "Happ"], "client": "Проверка", "request_id": str(uuid4())}


def test_guard(client, upstream, monkeypatch):
    owner = client.app.dependency_overrides.pop(get_current_admin)
    assert client.post(BASE + "/links", json=payload()).status_code in {401, 403}
    assert client.get(BASE + "/orders/45").status_code in {401, 403}
    client.app.dependency_overrides[get_current_admin] = owner
    monkeypatch.delenv("APPDOSTUP_API_KEY")
    assert client.get(BASE + "/apps").status_code == 503
    client.app.dependency_overrides[get_current_admin] = lambda: SimpleNamespace(username="staff")
    for path in ("/apps", "/balance", "/orders/45"):
        assert client.get(BASE + path).status_code == 403
    assert client.post(BASE + "/links", json=payload()).status_code == 403
    upstream.post.assert_not_called()
    upstream.get.assert_not_called()


def test_partner_lookup(client, upstream):
    upstream.get.side_effect = [
        httpx.Response(200, json={"apps": ["VK", {"name": "Happ", "price": 150}], "price": 170}),
        httpx.Response(200, json={"balance": 450, "can_issue": True}),
        httpx.Response(200, json={"id": 42, "status": "ready", "links": ["https://appdostup.ru/i/ok", "https://other.test"]}),
    ]
    assert client.get(BASE + "/apps").json()["apps"][1] == {"name": "Happ", "price": "150"}
    assert client.get(BASE + "/balance").json() == {"balance": "450", "can_issue": True}
    assert client.get(BASE + "/orders/42").json()["links"] == ["https://appdostup.ru/i/ok"]
    assert [c.args[0] for c in upstream.get.call_args_list] == ["apps", "balance", "orders/42"]
    for c in upstream.get.call_args_list:
        assert c.kwargs["headers"]["Authorization"] == "Bearer dummy"


@pytest.mark.parametrize("credit,enabled", [(0, False), ("350.50", True)])
def test_partner_balance_rub(client, upstream, credit, enabled):
    upstream.get.return_value = httpx.Response(200, json={
        "data": {"balance_rub": credit, "can_issue_links": enabled},
    })
    assert client.get(BASE + "/balance").json() == {"balance": str(credit), "can_issue": enabled}
    upstream.post.assert_not_called()


def test_unknown_balance_does_not_grant_access_or_echo_values(client, upstream):
    upstream.get.return_value = httpx.Response(200, json={
        "balance": 900, "can_issue": "false", "extra": "confidential",
    })
    response = client.get(BASE + "/balance")
    assert response.status_code == 502
    assert "confidential" not in response.text
    upstream.post.assert_not_called()


def test_idempotency_and_errors(client, upstream):
    body = payload()
    upstream.post.side_effect = [
        httpx.ReadTimeout("timeout"),
        httpx.Response(402, json={"error": "private", "code": "not_enough"}),
        httpx.Response(200, json={"order_id": "a1", "links": [{"url": "https://appdostup.ru/42"}]}),
    ]
    assert client.post(BASE + "/links", json=body).status_code == 502
    response = client.post(BASE + "/links", json=body)
    assert response.status_code == 402 and "private" not in response.text
    assert client.post(BASE + "/links", json=body).json()["id"] == "a1"
    for c in upstream.post.call_args_list:
        assert c.kwargs["headers"]["Idempotency-Key"] == body["request_id"]
        assert c.kwargs["json"] == {"apps": body["apps"], "client": body["client"]}


def test_limits(client, upstream):
    for apps in [[], [" "], ["VK", "VK"], list(map(str, range(21)))]:
        assert client.post(BASE + "/links", json={**payload(), "apps": apps}).status_code == 422
    upstream.post.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_rolling_window(monkeypatch, anyio_backend):
    uow = MagicMock()
    uow.__aenter__.return_value = uow
    uow.site_settings.session.execute = AsyncMock()
    uow.site_settings.get = AsyncMock(return_value=[100] * 60)
    uow.site_settings.set = AsyncMock()
    uow.commit = AsyncMock()
    monkeypatch.setattr(partner, "UnitOfWork", lambda: uow)
    monkeypatch.setattr(partner, "time", lambda: 159)
    with pytest.raises(HTTPException) as exc:
        await partner.reserve()
    assert exc.value.status_code == 429
    monkeypatch.setattr(partner, "time", lambda: 161)
    await partner.reserve()
    uow.site_settings.set.assert_awaited_once_with(partner.WINDOW, [161])
