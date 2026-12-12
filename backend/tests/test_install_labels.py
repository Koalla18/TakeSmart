"""App names in the catalog, staff tools, and the customer's purchase history."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.app.api.routers import install_orders as api


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def app():
    return api.InstallApp(
        id=uuid4(), account_id=uuid4(), name="Toastmas", title="Мобильный банк",
        staff_label="Т-Банк", search_aliases="Тинёк", staff_note="Заметка смены",
        bundle_id="test.original", store_id=15, source="import", is_active=True,
        sort=0, is_bank=True, in_store=True,
    )


@pytest.fixture
def db(monkeypatch, app):
    uow = MagicMock()
    uow.__aenter__.return_value = uow
    uow.commit = AsyncMock()
    uow.install_apps.get_by_id = AsyncMock(return_value=app)
    uow.install_apps.list_for = AsyncMock(return_value=[app])
    uow.install_accounts.list_all = AsyncMock(return_value=[SimpleNamespace(id=app.account_id, is_active=True, apple_id="example@example.org")])
    monkeypatch.setattr(api, "UnitOfWork", lambda: uow)
    monkeypatch.setattr(api, "_config", AsyncMock(return_value=api.InstallsConfig(storefront_enabled=True)))
    return uow


@pytest.mark.anyio
async def test_public_responses_keep_exact_name_and_exclude_private_fields(db, app):
    catalog = await api.public_catalog()
    assert catalog.apps[0].name == app.title
    snapshots = api._order_apps([app])
    assert snapshots[0]["staff_label"] == app.staff_label
    assert "staff_note" not in snapshots[0] and "search_aliases" not in snapshots[0]
    order = SimpleNamespace(
        apps=snapshots, number=1, account_id=None, status="ready", mode="staff",
        code_requested_at=None, code_requests=0, price=350, paid_at=None,
        created_at=api._now(), expires_at=None, rating=None,
    )
    app.name = "Changed later"
    public = await api._public_out(db, order, api.Response())
    assert public.apps[0]["purchase_name"] == "Toastmas"
    assert public.apps[0]["name"] == app.title
    for response in (catalog, public):
        for private in (app.staff_label, app.search_aliases, app.staff_note, "staff_label", "staff_note", "search_aliases"):
            assert private not in response.model_dump_json()
    del snapshots[0]["purchase_name"]
    assert (await api._public_out(db, order, api.Response())).apps[0]["name"] == app.title


@pytest.mark.anyio
async def test_import_preserves_labels_without_binding_lookalikes(db, app):
    email = "example@example.org"
    db.install_accounts.get_by_id = AsyncMock(return_value=SimpleNamespace(apple_id=email))
    db.install_stations.get_by_id = AsyncMock(return_value=SimpleNamespace(
        last_seen_at=api._now(), is_active=True, purchases_version=7,
        state={"apple": {"logged_in": True, "email": api.mask_email(email), "purchases_count": 2}},
        purchases=[
            {"bundle_id": app.bundle_id, "name": "New Release", "id": 15},
            {"bundle_id": "test.lookalike", "name": "Toastmas", "id": 25},
        ],
    ))
    ref = api.InstallApp(bundle_id="test.seed", name="Toastmas", is_active=True, staff_label="Т-Банк")
    absent = api.InstallApp(name="Old", bundle_id="old", source="import", is_active=True, account_id=app.account_id)
    db.install_apps.by_bundle = AsyncMock(side_effect=[{app.bundle_id: app, "old": absent}, {ref.bundle_id: ref}])
    result = await api.import_catalog(app.account_id, api.ImportIn(station_id=uuid4(), after_version=6))
    assert (result.created, result.updated) == (1, 1)
    assert app.search_aliases == "Тинёк, Toastmas" and app.name == "New Release"
    assert app.staff_label == "Т-Банк" and app.staff_note == "Заметка смены"
    assert ref.bundle_id == "test.seed"
    assert result.missing == 1 and absent.in_history is False
    assert app.in_history and app.history_checked_at
    assert api.catalog_visible([absent, app], {app.account_id}) == [app]
    added, = db.install_apps.session.add_all.call_args.args[0]
    assert not added.is_active and added.staff_label is None


@pytest.mark.anyio
async def test_imported_identity_is_locked(db, app):
    with pytest.raises(api.HTTPException) as err:
        await api.patch_app(app.id, api.AppPatch(name="Other"))
    assert err.value.status_code == 422
    with pytest.raises(api.HTTPException) as err:
        await api._resolve_account(db, [app], uuid4())
    assert err.value.status_code == 422


@pytest.mark.anyio
async def test_store_mismatch_invalidates_link(monkeypatch, db, app):
    client = MagicMock()
    response = MagicMock()
    response.json.return_value = {"results": [{"trackId": 15, "bundleId": "test.wrong"}]}
    client.__aenter__.return_value.get = AsyncMock(return_value=response)
    monkeypatch.setattr(api.httpx, "AsyncClient", lambda **kwargs: client)
    legitimate = api.InstallApp(bundle_id="test.wrong", store_id=15)
    db.install_apps.list_for.return_value = [app, legitimate]
    result = await api.check_store(api.StoreCheckIn())
    assert result.failed == 1 and result.in_store == 1 and app.in_store is None
    assert legitimate.in_store is True


def test_patch_clears_labels_without_changing_missing_fields():
    patch = api.AppPatch(staff_label="  Т-Банк  ", staff_note=" ")
    assert patch.model_dump(exclude_unset=True) == {"staff_label": "Т-Банк", "staff_note": None}
    assert api._previous_names("Alias, Old", "old", "New") == "Alias, Old"
    assert api._previous_names("x" * 500, "old", "New") == "x" * 500


@pytest.mark.anyio
async def test_disabled_storefront_does_not_return_manager_catalog(monkeypatch, db):
    config = api.InstallsConfig(storefront_enabled=False, staff_code_set=True)
    monkeypatch.setattr(api, "_config", AsyncMock(return_value=config))
    public = await api.public_catalog()
    assert public.staff_mode and not public.apps and not public.enabled
    db.install_apps.list_for.assert_not_awaited()
    gate = AsyncMock(return_value=config)
    monkeypatch.setattr(api, "_staff_gate", gate)
    body = api.PublicStaffCheckIn(code="sample")
    staff = await api._catalog_for_viewer(body, "test")
    gate.assert_awaited_once_with(db, body.code, "test")
    assert len(staff.apps) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["offline", "mismatch", "ambiguous", "empty", "loading", "simulation", "unchanged"])
async def test_refresh_never_imports_wrong_or_stale_history(db, app, failure):
    email = "example@example.org"
    db.install_accounts.get_by_id = AsyncMock(return_value=SimpleNamespace(apple_id=email))
    if failure == "ambiguous":
        db.install_accounts.list_all.return_value.append(SimpleNamespace(id=uuid4(), apple_id="extra@example.org"))
    db.install_stations.get_by_id = AsyncMock(return_value=SimpleNamespace(
        is_active=True, last_seen_at=None if failure == "offline" else api._now(),
        state={"apple": {"logged_in": True, "email": "other" if failure == "mismatch" else api.mask_email(email),
                         "purchases_count": 1},
               "console": {"purchases_loading": failure == "loading", "simulate": failure == "simulation"}},
        purchases_version=7, purchases=[] if failure == "empty" else [{"bundle_id": "example.app"}],
    ))
    with pytest.raises(api.HTTPException) as err:
        await api.import_catalog(app.account_id, api.ImportIn(station_id=uuid4(), after_version=7 if failure == "unchanged" else 6))
    assert err.value.status_code == 409
    db.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_refresh_queues_only_purchase_list(monkeypatch, db, app):
    email = "example@example.org"
    db.install_accounts.get_by_id = AsyncMock(return_value=SimpleNamespace(apple_id=email))
    db.install_stations.get_by_id = AsyncMock(return_value=SimpleNamespace(
        is_active=True, last_seen_at=api._now(), state={"apple": {"logged_in": True, "email": api.mask_email(email)}},
        purchases_version=12,
    ))
    command = AsyncMock()
    monkeypatch.setattr(api, "admin_station_command", command)
    assert await api.refresh_catalog(app.account_id, api.ImportIn(station_id=uuid4())) == {"after_version": 12}
    payload = command.await_args.args[1]
    assert payload.type == "refresh_purchases" and not payload.payload


@pytest.mark.anyio
async def test_help_has_no_code_delivery_route_or_credential(db):
    assert all(route.path != "/installs/orders/{order_id}/code" for route in api.router.routes)
    order = SimpleNamespace(
        apps=[], number=1, account_id=None, status="active", mode="staff",
        code_requested_at=api._now(), code_delivered_at=None, code_requests=1, price=350, paid_at=None,
        created_at=api._now(), expires_at=None, rating=None,
    )
    pending = await api._public_out(db, order, api.Response())
    assert pending.code.waiting and pending.code.value is None
    order.code_delivered_at = api._now()
    ack = await api._public_out(db, order, api.Response())
    assert not ack.code.waiting and ack.code.value is None
