"""Exercise the staff API without a running database or application workers."""
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.app import create_app
from src.app.api.admin.endpoints import get_current_admin
from src.app.database.models.trade_in_offer import TradeInOffer
from src.app.database.models.visit import Visit
from src.app.database.session import get_db

BASE = "/api/v1/admin/visits"
DATA = {"model": " iPhone 17 Pro ", "price": "89900.50", "phone": "0042"}


@pytest.fixture
def client():
    app = create_app()
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Visit.__table__.create(engine)
    TradeInOffer.__table__.create(engine)
    with engine.begin() as conn:
        # Only the projected catalogue columns are needed. The full products table uses JSONB.
        conn.exec_driver_sql("CREATE TABLE products (id, name, price, discount_price, is_active)")
        conn.exec_driver_sql("CREATE TABLE product_variants (product_id, name, price, discount_price, is_active)")
        conn.exec_driver_sql("""INSERT INTO products VALUES
            (1, 'iPhone 17 Pro', 95000, 94000, 1), (2, 'iPhone 17 Pro Max', 99000, NULL, 0),
            (3, 'iPad Air', 40000, 39000, 1),
            (4, 'Apple MacBook Pro M3 Max 18 GB', 300000, NULL, 1),
            (5, 'Смартфон Apple iPhone 18 Pro Max Бордовый', 264990, NULL, 1),
            (6, 'Смартфон Apple iPhone 18 Pro', 200000, NULL, 1)""")
        conn.exec_driver_sql("""INSERT INTO product_variants VALUES
            (1, '256 GB', 90000, 89900, 1), (1, '512 GB', 99000, NULL, 1),
            (1, '1 TB', 110000, NULL, 0),
            (5, '512ГБ, eSim', 270000, 264990, 1)""")
    with Session(engine) as session:
        session.add(TradeInOffer(name="iPhone 12", device_type="phone", device_label="Телефон",
                                 min_price=5000, max_price=10000))
        for model in ("iPhone 18 Pro Max", "MacBook Pro M3 Max 18 GB"):
            session.add(TradeInOffer(name=model, device_type="phone", device_label="Телефон",
                                     min_price=10000, max_price=20000))
        session.commit()

    async def database():
        with Session(engine, expire_on_commit=False) as db:
            for name in ("execute", "scalars", "scalar", "commit"):
                setattr(db, name, AsyncMock(wraps=getattr(db, name)))
            yield db

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_admin] = lambda: object()
    try:
        yield TestClient(app, base_url="http://localhost")
    finally:
        engine.dispose()


def test_only_static_files_are_public():
    public = TestClient(create_app())
    for path, mime in [("", "text/html"), ("/script", "text/javascript"), ("/style", "text/css")]:
        response = public.get(BASE + path)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith(mime)
    url = BASE + "/entries/" + str(uuid4())
    for response in (
        public.get(BASE + "/suggest?q=iphone"),
        public.post(BASE + "/search", json={}),
        public.post(BASE + "/entries", json=DATA),
        public.put(url, json=dict(DATA, version=1)),
        public.patch(url + "/status", json={"completed": True, "version": 1}),
    ):
        assert response.status_code == 401


def test_suggestions(client):
    def suggest(q, trade=False):
        response = client.get(BASE + "/suggest", params={"q": q, "trade_in": trade})
        assert response.status_code == 200
        return response.json()

    assert suggest("айфон 17 про") == [
        {"name": "iPhone 17 Pro — 256 GB", "price": "89900.00"},
        {"name": "iPhone 17 Pro — 512 GB", "price": "99000.00"},
    ]
    assert suggest("айпад эйр") == [{"name": "iPad Air", "price": "39000.00"}]
    assert suggest("айфон 12", True) == [{"name": "iPhone 12", "price": None, "min_price": "5000.00", "max_price": "10000.00"}]
    assert suggest("%") == []


@pytest.mark.parametrize("query", [
    "18 про макс", "18 Pro Max", "18промакс", "айфон18 пм", "18PROmax 512", "18 про max",
])
def test_pro_max_is_a_phone_model(client, query):
    result = client.get(BASE + "/suggest", params={"q": query})
    assert result.json() == [{
        "name": "Смартфон Apple iPhone 18 Pro Max Бордовый — 512ГБ, eSim", "price": "264990.00",
    }]


def test_trade_in_model_and_explicit_laptop_search(client):
    trade = client.get(BASE + "/suggest", params={"q": "18 про макс", "trade_in": True})
    assert [item["name"] for item in trade.json()] == ["iPhone 18 Pro Max"]
    mac = client.get(BASE + "/suggest", params={"q": "макбук про макс 18"})
    assert [item["name"] for item in mac.json()] == ["Apple MacBook Pro M3 Max 18 GB"]


def test_visit_lifecycle(client):
    def search(query="", **options):
        page = client.post(BASE + "/search", json=dict(query=query, **options))
        assert page.status_code == 200
        assert "no-store" in page.headers["cache-control"]
        return page.json()

    response = client.post(BASE + "/entries", json=DATA)
    assert response.status_code == 201
    row = response.json()
    assert row["phone"] == "0042" and row["model"] == "iPhone 17 Pro"
    url = BASE + "/entries/" + row["id"]
    changes = dict(DATA, version=1, price="89000.00", visitor="Max", trade_in_model="iPhone 12",
                   phone="+7 (900) 123-00-42", visit_date="2026-12-13", visit_time="14:30")
    updated = client.put(url, json=changes).json()
    assert updated["phone"] == "79001230042" and updated["version"] == 2
    assert updated["price"] == "89000.00"
    assert search("9001")["active"] == 0
    for query in ("0042", "8 900 123-00-42", "Max", "iphone 12"):
        assert search(query)["items"] == [updated]

    status = {"completed": True, "version": 2}
    done = client.patch(url + "/status", json=status).json()
    assert done["completed_at"] and done["version"] == 3
    assert client.patch(url + "/status", json=status).status_code == 409
    assert client.put(url, json=changes).status_code == 409
    assert search() == {"active": 0, "completed": 1, "items": []}
    assert search(completed=True)["items"][0]["id"] == row["id"]
    restored = client.patch(url + "/status", json={"version": 3, "completed": False}).json()
    assert restored["completed_at"] is None and restored["version"] == 4
    assert search()["items"][0]["trade_in_model"] == "iPhone 12"
    assert client.put(BASE + "/entries/" + str(uuid4()), json=changes).status_code == 404


def test_schedule_and_pages(client):
    for extra in ({}, {"visit_date": "2026-12-13"}, {"visit_date": "2026-12-13", "visit_time": "12:10"}):
        assert client.post(BASE + "/entries", json=dict(DATA, **extra)).status_code == 201
    first = client.post(BASE + "/search", json={"limit": 2}).json()
    assert first["active"] == 3
    assert [item["visit_time"] for item in first["items"]] == ["12:10:00", None]
    last = client.post(BASE + "/search", json={"offset": 2}).json()
    assert len(last["items"]) == 1 and last["items"][0]["visit_date"] is None


@pytest.mark.parametrize("invalid", [
    {"phone": "12345"}, {"price": 0}, {"model": " "}, {"trade_in_model": "  "},
    {"visit_time": "12:30"}, {"visit_date": "2026-12-13", "visit_time": "14:30:00+03:00"},
    {"completed_at": "2026-12-13T12:00:00Z"},
])
def test_invalid_visit(client, invalid):
    assert client.post(BASE + "/entries", json=dict(DATA, **invalid)).status_code == 422


def test_embedded_view_only_allows_same_origin():
    with_embed = TestClient(create_app())
    for path, rule in [("", "'none'"), ("/embedded", "'self'")]:
        response = with_embed.get(BASE + path)
        assert response.status_code == 200
        assert f"frame-ancestors {rule}" in response.headers["Content-Security-Policy"]


def test_estimate_lifecycle_and_legacy_edit(client):
    item = dict(DATA, trade_in_model="iPhone 12", trade_in_estimate="32000.75")
    created = client.post(BASE + "/entries", json=item)
    assert created.status_code == 201
    url = BASE + "/entries/" + created.json()["id"]
    assert created.json()["trade_in_estimate"] == "32000.75"
    done = client.patch(url + "/status", json={"completed": True, "version": 1})
    assert done.json()["trade_in_estimate"] == "32000.75"
    archived = client.post(BASE + "/search", json={"completed": True}).json()
    assert archived["items"][0]["trade_in_estimate"] == "32000.75"
    restored = client.patch(url + "/status", json={"completed": False, "version": 2})
    assert restored.json()["trade_in_estimate"] == "32000.75"
    legacy = dict(DATA, version=3, trade_in_model="iPhone 12", visitor="Test")
    assert client.put(url, json=legacy).json()["trade_in_estimate"] == "32000.75"
    changed = dict(legacy, version=4, trade_in_estimate="92000.00")
    assert client.put(url, json=changed).json()["trade_in_estimate"] == "92000.00"
    assert client.put(url, json=dict(legacy, version=5, trade_in_model="Other")).json()["trade_in_estimate"] is None
    assert client.put(url, json=dict(changed, version=6, trade_in_estimate=None)).json()["trade_in_estimate"] is None


@pytest.mark.parametrize("invalid", [
    {"trade_in_estimate": "12000"},
    {"trade_in_estimate": "-1", "trade_in_model": "iPhone 12"},
    {"trade_in_estimate": "0.001", "trade_in_model": "iPhone 12"},
])
def test_invalid_trade_estimate(client, invalid):
    assert client.post(BASE + "/entries", json=dict(DATA, **invalid)).status_code == 422


def test_calendar_respects_tab_and_query_across_pages(client):
    def search(**params):
        return client.post(BASE + "/search", json={"calendar_month": "2026-12-01", **params}).json()

    for day in ("2026-12-01", "2026-12-01", "2026-12-31", "2027-01-01", None):
        created = client.post(BASE + "/entries", json=dict(DATA, visit_date=day))
        assert created.status_code == 201
        if day == "2026-12-31":
            entry = created.json()["id"]
    assert search(limit=1)["days"] == ["2026-12-01", "2026-12-31"]
    assert search(query="other")["days"] == []
    assert search(visit_date="2026-12-01")["active"] == 2
    assert search(visit_date="2026-12-02")["items"] == []
    client.patch(BASE + f"/entries/{entry}/status", json={"version": 1, "completed": True})
    assert search()["days"] == ["2026-12-01"]
    archive = search(completed=True, visit_date="2026-12-31")
    assert archive["days"] == ["2026-12-31"]
    assert archive["completed"] == 1 and archive["active"] == 0
    assert archive["items"][0]["id"] == entry
