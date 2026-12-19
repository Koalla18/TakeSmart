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
    uow.install_apps.session.execute = AsyncMock()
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


@pytest.mark.anyio
async def test_archive_is_private_additive_and_idempotent(db, app):
    account = (await db.install_accounts.list_all())[0]
    db.install_accounts.get_by_id = AsyncMock(return_value=account)
    known = {app.bundle_id: app}
    db.install_apps.by_bundle = AsyncMock(return_value=known)
    body = api.ArchiveIn(filename="AppsListAccount_example@example.org.txt", apps=[
        {"name": "New name", "store_id": 15},
        {"name": "СберБанк Онлайн — с Салютом", "store_id": 492224193},
        {"name": "Duplicate", "store_id": 492224193},
    ])
    with pytest.raises(api.HTTPException):
        await api.import_archive(account.id, body.model_copy(update={"filename": "AppsListAccount_other@example.org.txt"}))
    db.install_apps.session.add_all.assert_not_called()
    result = await api.import_archive(account.id, body)
    assert result.created == 1 and app.name == "Toastmas"
    db.install_apps.by_bundle.assert_awaited_once_with(account.id)
    added, = db.install_apps.session.add_all.call_args.args[0]
    assert added.is_bank and added.account_id == account.id and added.source == "archive"
    assert added.in_history is None and added.in_store is None and not added.is_active
    known[added.bundle_id] = added
    assert (await api.import_archive(account.id, body)).created == 0
    db.install_apps.get_many = AsyncMock(return_value=[added])
    db.install_apps.get_by_id = AsyncMock(return_value=added)
    assert api.catalog_visible([added], {account.id}) == []
    with pytest.raises(api.HTTPException):
        await api.bulk_catalog(api.AppBulkIn(ids=[added.id], is_active=True))
    with pytest.raises(api.HTTPException):
        await api.patch_app(added.id, api.AppPatch(is_active=True))
    with pytest.raises(api.HTTPException):
        await api._pick_apps(db, [added.id], public=True)
    chosen, _ = await api._pick_apps(db, [added.id], public=False, want_account_id=account.id)
    snapshot, = api._order_apps(chosen)
    assert snapshot["store_id"] == 492224193 and not snapshot["bundle_id"]


@pytest.mark.anyio
async def test_mac_enriches_only_matching_archive_id(db, app):
    account = (await db.install_accounts.list_all())[0]
    db.install_accounts.get_by_id = AsyncMock(return_value=account)
    app.source, app.bundle_id, app.is_active = "archive", "archive:15", False
    other = api.InstallApp(source="archive", bundle_id="archive:18", store_id=18, name=app.name)
    db.install_apps.by_bundle = AsyncMock(side_effect=[{app.bundle_id: app, other.bundle_id: other}, {}])
    db.install_stations.get_by_id = AsyncMock(return_value=SimpleNamespace(
        last_seen_at=api._now(), is_active=True, purchases_version=3,
        state={"apple": {"logged_in": True, "email": api.mask_email(account.apple_id), "purchases_count": 1}},
        purchases=[{"bundle_id": "test.confirmed", "name": "Now", "id": 15}],
    ))
    result = await api.import_catalog(account.id, api.ImportIn(station_id=uuid4(), after_version=2))
    assert (result.created, result.updated, result.missing) == (0, 1, 0)
    assert app.bundle_id == "test.confirmed" and app.in_history and app.source == "import"
    assert app.staff_label == "Т-Банк" and not app.is_active and "Toastmas" in app.search_aliases
    assert other.source == "archive" and other.in_history is None


@pytest.mark.anyio
@pytest.mark.parametrize("source,available", [("import", True), ("archive", False)])
async def test_remote_order_limits_access_to_selected_release(db, app, source, available):
    app.source = source
    app.in_store = True
    db.install_accounts.get_by_id = AsyncMock(return_value=SimpleNamespace(apple_id="private@example.org"))
    order = SimpleNamespace(
        apps=api._order_apps([app]), number=7, account_id=app.account_id, status="active", mode="self",
        code_requested_at=None, code_requests=0, price=0, paid_at=None, created_at=api._now(),
        expires_at=None, rating=None,
    )
    response = api.Response()
    result = await api._public_out(db, order, response)
    db.install_accounts.get_by_id.assert_not_awaited()
    assert result.apple_id is None and result.code.value is None
    assert result.apps[0]["in_store"] is available
    assert result.apps[0]["store_id"] == app.store_id
    assert result.apps[0]["purchase_name"] == app.name
    assert response.headers["Cache-Control"] == "no-store"
    assert all(value not in result.model_dump_json() for value in
               ("private@example.org", app.staff_label, app.staff_note, str(app.account_id)))
    del order.apps[0]["in_store"]
    legacy = await api._public_out(db, order, response)
    assert legacy.apps[0]["in_store"] is None


@pytest.mark.anyio
async def test_lookup_creates_private_listing_without_claiming_purchase(db, app, monkeypatch):
    client = MagicMock()
    result = MagicMock()
    listing = dict(trackId=6832936660, kind="software", bundleId="test.app", trackName="Sample")
    result.json.return_value = {"results": [listing]}
    client.__aenter__.return_value.get = AsyncMock(return_value=result)
    monkeypatch.setattr(api.httpx, "AsyncClient", lambda **kwargs: client)
    db.install_accounts.get_by_id = AsyncMock(return_value=SimpleNamespace(is_active=True))
    db.install_apps.by_bundle = AsyncMock(return_value={})
    db.install_apps.create = AsyncMock(side_effect=lambda **kw: api.InstallApp(id=uuid4(), sort=0, **kw))
    body = api.StoreAddIn(account_id=app.account_id, store_id=listing["trackId"], staff_label="Private")
    row = await api.add_from_store(body)
    assert row.name == "Sample" and row.staff_label == "Private" and row.in_store
    assert row.source == "manual" and row.in_history is None and not row.is_active
    db.install_apps.by_bundle.return_value = {"test.app": row}
    with pytest.raises(api.HTTPException) as duplicate:
        await api.add_from_store(body)
    assert duplicate.value.status_code == 409
    listing["trackId"] = 13
    with pytest.raises(api.HTTPException) as mismatch:
        await api.add_from_store(body)
    assert mismatch.value.status_code == 404
    db.install_apps.create.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["confirmed", "hidden"])
async def test_private_release_decision_and_undo(db, app, action):
    db.install_apps.session.scalar = AsyncMock(return_value=app)
    admin = SimpleNamespace(username="private-manager")
    body = api.PublisherReviewIn(**app.review_scope(), label=app.staff_label, action=action, previous_at=None)
    result = await api.review_app(app.id, body, admin)
    assert result.publisher_review["status"] == action
    assert result.publisher_review["by"] == admin.username
    assert (await api.list_catalog())[0].publisher_review == result.publisher_review
    assert app.in_store and app.is_active and app.staff_label == "Т-Банк"
    assert "publisher_review" not in api._order_apps([app])[0]
    assert admin.username not in (await api.public_catalog()).model_dump_json()
    with pytest.raises(api.HTTPException) as stale:
        await api.review_app(app.id, body, admin)
    assert stale.value.status_code == 409
    body.action = "reset"
    body.previous_at = result.publisher_review["at"]
    assert (await api.review_app(app.id, body, admin)).publisher_review is None
    assert db.commit.await_count == 2


@pytest.mark.anyio
async def test_release_change_requires_review_again(db, app):
    db.install_apps.session.scalar = AsyncMock(return_value=app)
    admin = SimpleNamespace(username="private-manager")
    body = api.PublisherReviewIn(**app.review_scope(), label=app.staff_label, action="confirmed", previous_at=None)
    app.store_id = 16
    with pytest.raises(api.HTTPException) as stale:
        await api.review_app(app.id, body, admin)
    assert stale.value.status_code == 409
    db.commit.assert_not_awaited()
    app.store_id = 15
    await api.review_app(app.id, body, admin)
    app.bundle_id = "another.app"
    assert app.publisher_review is None
    app.bundle_id = body.bundle_id
    db.install_apps.update = AsyncMock(return_value=app)
    await api.patch_app(app.id, api.AppPatch(staff_label="Другое название"))
    db.install_apps.update.assert_awaited_once_with(app.id, staff_label="Другое название", review_record=None)


def test_only_remote_desk_allows_large_selections(app):
    ids = [uuid4() for _ in range(445)]
    selection = [api.DeskRelease(id=k, store_id=idx+1, name="App", bundle_id="a.b", review_at=None)
                 for idx, k in enumerate(ids)]
    body = dict(app_ids=ids, mode="self", account_id=app.account_id)
    assert len(api.OrderCreateIn(**body, selection=selection).app_ids) == len(ids)
    for extra in ({}, {"selection": selection[:-1]}, {"selection": selection, "for_self": True}):
        with pytest.raises(ValueError):
            api.OrderCreateIn(**body, **extra)


@pytest.mark.anyio
async def test_desk_shares_only_explicitly_checked_service(db, app):
    app.source = "archive"
    item = api.DeskRelease(id=app.id, store_id=app.store_id, name=app.name, bundle_id=app.bundle_id,
                           review_at=None, service="Проверенный сервис")
    with pytest.raises(api.HTTPException):
        api._desk_snapshot([app], [item], app.account_id, {})
    app.review_record = {"scope": app.review_scope(), "decision": {
        "status": "confirmed", "label": item.service, "at": "now", "by": "reviewer"}}
    item.review_at = "now"
    snapshot = api._desk_snapshot([app], [item], app.account_id, {})
    db.install_accounts.get_by_id = AsyncMock(return_value=SimpleNamespace(apple_id="demo@example.org", is_active=True))
    order = SimpleNamespace(apps=snapshot, number=1, account_id=app.account_id, status="active", mode="self",
                            code_requested_at=None, code_requests=0, price=0, paid_at=None,
                            created_at=api._now(), expires_at=None, rating=None)
    result = await api._public_out(db, order, api.Response())
    assert result.apps[0]["service"] == item.service and result.apps[0]["purchase_name"] == app.name
    assert not result.apps[0]["in_store"] and result.apple_id is None
    assert all(v not in result.model_dump_json() for v in ("reviewer", app.staff_label, app.staff_note))
    app.review_record["decision"]["status"] = "hidden"
    item.service = None
    with pytest.raises(api.HTTPException):
        api._desk_snapshot([app], [item], app.account_id, {})
    app.review_record = None
    with pytest.raises(api.HTTPException):
        api._desk_snapshot([app], [item], app.account_id, {})


@pytest.mark.anyio
@pytest.mark.parametrize("source,history,expected", [
    ("archive", None, True), ("import", True, True), ("import", None, False), ("manual", None, False),
])
async def test_active_qr_only_identifies_purchases_with_a_mask(db, app, source, history, expected):
    app.source, app.in_history = source, history
    item = api.DeskRelease(id=app.id, store_id=app.store_id, name=app.name, bundle_id=app.bundle_id, review_at=None)
    snapshot = api._desk_snapshot([app], [item], app.account_id, {})
    account = SimpleNamespace(apple_id="shop@example.org", is_active=True)
    db.install_accounts.get_by_id = AsyncMock(return_value=account)
    order = SimpleNamespace(apps=snapshot, number=1, account_id=app.account_id, status="ready", mode="self",
                            code_requested_at=None, code_requests=0, price=0, paid_at=None,
                            created_at=api._now(), expires_at=None, rating=None)
    for status in ("ready", "active", "expired", "cancelled", "done"):
        order.status = status
        result = await api._public_out(db, order, api.Response())
        assert result.apple_id is None and account.apple_id not in result.model_dump_json()
        assert result.history_account_hint == ("sh***@example.org" if expected and status == "active" else None)
        assert result.apps[0]["history_source"] == (source if expected else None)
    order.status = "active"
    account.is_active = False
    assert (await api._public_out(db, order, api.Response())).history_account_hint is None
    if not expected:
        db.install_accounts.get_by_id.assert_not_awaited()


@pytest.mark.anyio
async def test_pending_help_is_idempotent(db, monkeypatch):
    order = SimpleNamespace(apps=[], number=2, account_id=None, status="active", mode="self",
                            code_requested_at=api._now(), code_delivered_at=None, code_requests=1,
                            price=0, paid_at=None, created_at=api._now(), expires_at=None, rating=None)
    monkeypatch.setattr(api, "_public_order", AsyncMock(return_value=order))
    tasks = api.BackgroundTasks()
    result = await api.public_request_code("token", api.Response(), tasks)
    assert result.code.waiting and result.code.value is None
    assert result.code.requests == 1 and not tasks.tasks
    db.commit.assert_not_awaited()
