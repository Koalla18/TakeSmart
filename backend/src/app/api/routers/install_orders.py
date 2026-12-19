"""
Услуга «Приложения на iPhone», модель «аккаунт салона»: /installs/*

  /installs/accounts, /installs/catalog — Apple ID салона и каталог приложений из его истории покупок
  /installs/settings                    — цены, окно установки, витрина на сайте
  /installs/orders                      — заказы (админка)
  /installs/public/*                    — витрина и персональная страница заказа /i/<token>

Историю обновляет помощник на Mac. В заказах передаются только запросы помощи,
без паролей и одноразовых кодов Apple.
"""
from __future__ import annotations

import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import select

from src.app.api.admin.endpoints import get_current_admin
from src.app.core.logger import get_logger
from src.app.core.push_service import send_push_to_all
from src.app.database.models.admin import Admin
from src.app.database.repositories.iphone_install_repository import station_online
from src.app.schemas.iphone_install import StationCommandIn
from src.app.api.routers.installs import admin_station_command
from src.app.database.models.install_order import InstallAccount, InstallApp, InstallOrder
from src.app.database.unit_of_work import UnitOfWork
from src.app.core.security import get_password_hash, verify_password
from src.app.schemas.install_order import (
    AccountIn, AccountOut, AccountPatch, AppBulkIn, AppCreate, AppOut, AppPatch, ArchiveIn, ImportIn, ImportOut,
    InstallsConfig, OrderActionIn, OrderAppPatch, OrderCreateIn, OrderOut, OrderStatsOut,
    PublicAppDoneIn, PublicCatalogApp, PublicCatalogOut, PublicCodeState, PublicFinishIn,
    PublicOrderCreatedOut, PublicOrderCreateIn, PublicOrderOut, PublicStaffCheckIn, PublicStaffOrderIn, StaffCodeIn,
    DeskRelease, PublisherReviewIn, StoreAddIn, StoreCheckIn, StoreCheckOut,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/installs", tags=["iPhone installs · заказы"])

ADMIN = [Depends(get_current_admin)]
CONFIG_KEY = "installs_config"
MAX_EVENTS = 100
OPEN_STATUSES = ("new", "ready", "active")

CODE_REQUEST_GAP_SECONDS = 20

# Заявки с сайта: не больше PUBLIC_CREATE_LIMIT с одного адреса в час
PUBLIC_CREATE_HITS: dict[str, list[float]] = {}
PUBLIC_CREATE_LIMIT = 5
ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"
ITUNES_CHUNK = 150

# Подбор пароля менеджера: не больше STAFF_TRY_LIMIT неверных попыток с адреса за окно
STAFF_TRY_HITS: dict[str, list[float]] = {}
STAFF_TRY_LIMIT = 8
STAFF_TRY_WINDOW = 300
STAFF_HASH_KEY = "staff_code_hash"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def mask_email(email: str | None) -> str | None:
    """Как помощник на Mac маскирует Apple ID: первые два символа и домен."""
    if not email or "@" not in email:
        return None
    name, domain = email.split("@", 1)
    return f"{name[:2]}***@{domain}"


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def _raw_config(uow: UnitOfWork) -> dict[str, Any]:
    raw = await uow.site_settings.get(CONFIG_KEY)
    return raw if isinstance(raw, dict) else {}


async def _config(uow: UnitOfWork) -> InstallsConfig:
    raw = await _raw_config(uow)
    try:
        cfg = InstallsConfig(**{k: v for k, v in raw.items() if k != STAFF_HASH_KEY})
    except ValidationError:
        logger.warning("installs_config_invalid")
        cfg = InstallsConfig()
    cfg.staff_code_set = bool(raw.get(STAFF_HASH_KEY))
    return cfg


def _staff_allowed(ip: str) -> bool:
    now = time.time()
    hits = [t for t in STAFF_TRY_HITS.get(ip, []) if now - t < STAFF_TRY_WINDOW]
    STAFF_TRY_HITS[ip] = hits
    return len(hits) < STAFF_TRY_LIMIT


def _staff_fail(ip: str) -> None:
    STAFF_TRY_HITS.setdefault(ip, []).append(time.time())


async def _verify_staff(uow: UnitOfWork, code: str) -> bool:
    raw = await _raw_config(uow)
    h = raw.get(STAFF_HASH_KEY)
    try:
        return bool(h) and verify_password(code, h)
    except Exception:  # noqa: BLE001 — битый хэш не должен ронять запрос
        return False


def _price_for(cfg: InstallsConfig, count: int) -> int:
    return count * (cfg.bulk_price if count >= cfg.bulk_min else cfg.price)


def _events(order: InstallOrder | None, who: str, msg: str) -> list[dict[str, Any]]:
    log = list((order.events if order else None) or [])
    log.append({"t": _now().isoformat(timespec="seconds"), "who": who, "msg": msg[:300]})
    return log[-MAX_EVENTS:]


def _code_waiting(order: InstallOrder) -> bool:
    return order.status == "active" and order.code_requested_at is not None and (
        order.code_delivered_at is None or order.code_delivered_at < order.code_requested_at)


def _seconds_left(order: InstallOrder) -> int | None:
    if order.status != "active" or not order.expires_at:
        return None
    return max(0, int((order.expires_at - _now()).total_seconds()))


async def _expire(uow: UnitOfWork, order: InstallOrder) -> tuple[InstallOrder, bool]:
    """Окно установки вышло — заказ закрывается сам при первом же чтении."""
    if order.status == "active" and order.expires_at and order.expires_at <= _now():
        fresh = await uow.install_orders.update(order.id, status="expired",
                                                events=_events(order, "system", "Время на установку вышло"))
        return fresh or order, True
    return order, False


async def _order_out(order: InstallOrder, cfg: InstallsConfig, accounts: dict[UUID, InstallAccount]) -> OrderOut:
    acc = accounts.get(order.account_id) if order.account_id else None
    return OrderOut(
        id=order.id, number=order.number, token=order.token, account_id=order.account_id,
        account_label=(acc.label if acc else order.account_label), apple_id=(acc.apple_id if acc else None),
        status=order.status, mode=order.mode, source=order.source, apps=order.apps or [], price=order.price,
        customer_name=order.customer_name, customer_phone=order.customer_phone, note=order.note,
        created_by=order.created_by, created_at=order.created_at, paid_at=order.paid_at, started_at=order.started_at,
        expires_at=order.expires_at, finished_at=order.finished_at, seconds_left=_seconds_left(order),
        code_requests=order.code_requests, code_limit=cfg.code_limit, code_requested_at=order.code_requested_at,
        code_value=None, code_delivered_at=order.code_delivered_at,
        code_waiting=_code_waiting(order), events=order.events or [], rating=order.rating, feedback=order.feedback,
    )


BANK_WORDS = ("банк", "bank", "сбер", "втб", "тинькофф", "халва")


def _previous_names(aliases: str | None, old_name: str, new_name: str) -> str | None:
    """Сохраняем прошлое имя целиком, не вытесняя заданные вручную слова."""
    terms = [part.strip() for part in (aliases or "").split(",") if part.strip()]
    if old_name.casefold() in {new_name.casefold(), *(t.casefold() for t in terms)}:
        return aliases
    merged = ", ".join([*terms, old_name])
    return merged if len(merged) <= 500 else aliases


def _guess_bank(name: str, genre: str | None) -> bool:
    low = (name or "").lower()
    return (genre or "") == "Finance" or any(w in low for w in BANK_WORDS)


def _pool_meta(app: InstallApp, pool: dict[str, InstallApp]) -> tuple[str | None, bool, str | None]:
    """Группа, пометка «банк» и иконка: у записи аккаунта их может не быть — берём из общего пула."""
    ref = pool.get(app.bundle_id) if app.account_id is not None else None
    if ref and app.store_id and ref.store_id and app.store_id != ref.store_id:
        ref = None
    category = app.category or (ref.category if ref else None)
    is_bank = app.is_bank or bool(ref and ref.is_bank)
    icon = app.icon_url or (ref.icon_url if ref else None)
    return category, is_bank, icon


async def _accounts_map(uow: UnitOfWork) -> dict[UUID, InstallAccount]:
    return {a.id: a for a in await uow.install_accounts.list_all()}


async def _resolve_account(uow: UnitOfWork, apps: list[InstallApp], want: UUID | None) -> InstallAccount | None:
    """Каким Apple ID салона ставить заказ. Пусто — значит аккаунт ещё не настроен."""
    owned = {a.account_id for a in apps if a.account_id}
    if len(owned) > 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Выбранные приложения привязаны к разным Apple ID салона. Оформите их отдельными заказами: "
                            "на телефоне одновременно вводится только один аккаунт.")
    if want is not None:
        if owned and want not in owned:
            raise HTTPException(422, "Выберите версию приложения из покупок выбранного Apple ID")
        acc = await uow.install_accounts.get_by_id(want)
        if not acc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Apple ID салона не найден")
        return acc
    if owned:
        return await uow.install_accounts.get_by_id(next(iter(owned)))
    # Все приложения из общего пула — берём единственный активный Apple ID салона, если он один
    actives = [a for a in await uow.install_accounts.list_all() if a.is_active]
    return actives[0] if len(actives) == 1 else None


async def _pick_apps(uow: UnitOfWork, app_ids: list[UUID], *, public: bool,
                     want_account_id: UUID | None = None) -> tuple[list[InstallApp], InstallAccount | None]:
    """Приложения заказа в порядке выбора и аккаунт салона для установки (может быть пустым)."""
    ids = list(dict.fromkeys(app_ids))
    rows = {r.id: r for r in await uow.install_apps.get_many(ids)}
    if len(rows) != len(ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Приложение не найдено в каталоге — обновите страницу")
    apps = [rows[i] for i in ids]
    if any(a.in_history is False for a in apps) or (public and any(not a.is_active or a.source == "archive" for a in apps)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Часть приложений больше недоступна — обновите страницу")
    account = await _resolve_account(uow, apps, want_account_id)
    if public and account and not account.is_active:
        account = None
    return apps, account


def _order_apps(apps: list[InstallApp], pool: dict[str, InstallApp] | None = None) -> list[dict[str, Any]]:
    pool = pool or {}
    return [{
        "key": uuid4().hex[:10], "app_id": str(a.id), "bundle_id": "" if a.source == "archive" else a.bundle_id,
        "store_id": a.store_id,
        # A receipt alone does not imply that a public product page still exists.
        "in_store": bool(a.source != "archive" and a.in_store is True and a.store_id),
        "name": a.title or a.name, "purchase_name": a.name, "staff_label": a.staff_label,
        "icon_url": _pool_meta(a, pool)[2], "version": a.version, "status": "pending",
    } for a in apps]


async def _push(title: str, body: str, order: InstallOrder) -> None:
    try:
        await send_push_to_all(title, body, url=f"/admin?tab=installs&order={order.id}", tag=f"install-{order.number}")
    except Exception as exc:  # noqa: BLE001 — пуш не должен ронять заказ
        logger.error("install_push_error", error=str(exc))


# ═════════════════════════════════════════════════════════════════════════════
# Аккаунты салона
# ═════════════════════════════════════════════════════════════════════════════

def _account_out(a: InstallAccount, counts: dict[UUID, tuple[int, int]]) -> AccountOut:
    total, active = counts.get(a.id, (0, 0))
    return AccountOut(id=a.id, label=a.label, apple_id=a.apple_id, note=a.note, is_active=a.is_active,
                      apps_total=total, apps_active=active, created_at=a.created_at)


@router.get("/accounts", response_model=list[AccountOut], dependencies=ADMIN, summary="Apple ID салона")
async def list_accounts() -> list[AccountOut]:
    async with UnitOfWork() as uow:
        counts = await uow.install_apps.counts()
        return [_account_out(a, counts) for a in await uow.install_accounts.list_all()]


@router.post("/accounts", response_model=AccountOut, status_code=status.HTTP_201_CREATED, dependencies=ADMIN)
async def create_account(body: AccountIn) -> AccountOut:
    async with UnitOfWork() as uow:
        for a in await uow.install_accounts.list_all():
            if a.apple_id.lower() == body.apple_id.lower():
                raise HTTPException(status.HTTP_409_CONFLICT, "Такой Apple ID уже добавлен")
        account = await uow.install_accounts.create(label=body.label, apple_id=body.apple_id, note=body.note)
        await uow.commit()
        return _account_out(account, {})


@router.patch("/accounts/{account_id}", response_model=AccountOut, dependencies=ADMIN)
async def patch_account(account_id: UUID, body: AccountPatch) -> AccountOut:
    data = body.model_dump(exclude_unset=True)
    async with UnitOfWork() as uow:
        account = await uow.install_accounts.get_by_id(account_id)
        if not account:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Аккаунт не найден")
        if data:
            if "apple_id" in data and (data["apple_id"] or "").lower() != account.apple_id.lower():
                raise HTTPException(409, "Добавьте новый Apple ID отдельно, чтобы не смешать истории покупок")
            account = await uow.install_accounts.update(account_id, **data)
            await uow.commit()
        return _account_out(account, await uow.install_apps.counts())


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=ADMIN,
               summary="Удалить аккаунт вместе с его каталогом")
async def delete_account(account_id: UUID) -> Response:
    async with UnitOfWork() as uow:
        if await uow.install_orders.open_for_account(account_id):
            raise HTTPException(status.HTTP_409_CONFLICT, "По этому аккаунту есть незакрытые заказы — сначала завершите или отмените их")
        if not await uow.install_accounts.delete(account_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Аккаунт не найден")
        await uow.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _purchase_station(uow: UnitOfWork, account_id: UUID, station_id: UUID):
    account = await uow.install_accounts.get_by_id(account_id)
    station = await uow.install_stations.get_by_id(station_id)
    if not account or not station:
        raise HTTPException(404, "Аккаунт или помощник не найден")
    if not station.is_active or not station_online(station):
        raise HTTPException(409, "Помощник на Mac не на связи")
    state = station.state or {}
    apple = state.get("apple") or {}
    console = state.get("console") or {}
    if console.get("simulate"):
        raise HTTPException(409, "В режиме демонстрации импорт отключён")
    if not apple.get("logged_in"):
        raise HTTPException(409, "Завершите вход на Mac")
    expected = (mask_email(account.apple_id) or "").casefold()
    if not expected or expected != str(apple.get("email") or "").casefold():
        raise HTTPException(409, "На Mac другой Apple ID. Проверьте выбранный аккаунт.")
    # Older helpers only report the masked address. Never guess between two matching accounts.
    if any(a.id != account_id and (mask_email(a.apple_id) or "").casefold() == expected
           for a in await uow.install_accounts.list_all()):
        raise HTTPException(409, "Несколько Apple ID с одинаковой маской. Нельзя однозначно выбрать историю.")
    return station


@router.post("/accounts/{account_id}/refresh", dependencies=ADMIN)
async def refresh_catalog(account_id: UUID, body: ImportIn) -> dict:
    async with UnitOfWork() as uow:
        station = await _purchase_station(uow, account_id, body.station_id)
        state = station.state or {}
        if state.get("busy") or (state.get("console") or {}).get("purchases_loading"):
            raise HTTPException(409, "Дождитесь завершения текущей операции на Mac")
        version = station.purchases_version or 0
    await admin_station_command(body.station_id, StationCommandIn(type="refresh_purchases", payload={}))
    return {"after_version": version}


async def _lock_catalog(uow: UnitOfWork, account_id: UUID) -> None:
    # Сериализуем две сверки одного аккаунта, включая повторную отправку из второй вкладки.
    await uow.install_apps.session.execute(
        select(InstallAccount.id).where(InstallAccount.id == account_id).with_for_update()
    )


@router.post("/accounts/{account_id}/archive", response_model=ImportOut, dependencies=ADMIN,
             summary="Дополнить закрытый каталог из файла IPA Downloader")
async def import_archive(account_id: UUID, body: ArchiveIn) -> ImportOut:
    async with UnitOfWork() as uow:
        await _lock_catalog(uow, account_id)
        account = await uow.install_accounts.get_by_id(account_id)
        if not account or not account.is_active:
            raise HTTPException(409, "Выберите активный Apple ID")
        if sum(a.apple_id.casefold() == account.apple_id.casefold() for a in await uow.install_accounts.list_all()) > 1:
            raise HTTPException(409, "У этого Apple ID две записи. Уточните аккаунт перед сверкой.")
        # Имя файла защищает от случайной путаницы. Это не подтверждение покупки Apple.
        if body.filename.casefold() != f"AppsListAccount_{account.apple_id}.txt".casefold():
            raise HTTPException(422, "Файл относится к другому Apple ID")
        known = await uow.install_apps.by_bundle(account_id)
        seen = {a.store_id for a in known.values() if a.in_history is not False}
        added = []
        for item in body.apps:
            if item.store_id in seen:
                continue
            seen.add(item.store_id)
            # Ключ для уникальности в БД. Не подставляем его как Bundle ID для Apple.
            key = f"archive:{item.store_id}"
            if key in known:
                continue
            bank = _guess_bank(item.name, None)
            added.append(InstallApp(
                id=uuid4(), account_id=account_id, store_id=item.store_id, name=item.name,
                bundle_id=key, source="archive", is_active=False, is_bank=bank,
                category="Банки" if bank else None, sort=10000,
            ))
        ids = [a.id for a in added]
        if added:
            uow.install_apps.session.add_all(added)
        await uow.commit()
    return ImportOut(total=len(body.apps), created=len(ids), updated=0, created_ids=ids)


@router.post("/accounts/{account_id}/import", response_model=ImportOut, dependencies=ADMIN,
             summary="Сохранить обновлённую историю покупок")
async def import_catalog(account_id: UUID, body: ImportIn) -> ImportOut:
    async with UnitOfWork() as uow:
        await _lock_catalog(uow, account_id)
        station = await _purchase_station(uow, account_id, body.station_id)
        state = station.state or {}
        if body.after_version is None:
            raise HTTPException(409, "Обновите страницу и запросите новую историю на Mac")
        if (station.purchases_version or 0) <= body.after_version or (state.get("console") or {}).get("purchases_loading"):
            raise HTTPException(409, {"code": "reading", "message": "Mac читает историю покупок"})
        purchases = station.purchases or []
        if not purchases or (state.get("apple") or {}).get("purchases_count") != len(purchases):
            raise HTTPException(409, "Пустая или неполная история. Прежний каталог сохранён.")
        checked_at = _now()
        seen = set()
        known = await uow.install_apps.by_bundle(account_id)
        pool = await uow.install_apps.by_bundle(None)
        created_ids: list[UUID] = []
        updated = 0
        new_rows: list[InstallApp] = []
        for p in purchases:
            bundle = str(p.get("bundle_id") or "").strip()[:200]
            if not bundle or bundle.startswith("archive:"):
                continue
            seen.add(bundle)
            name = str(p.get("name") or bundle).strip()[:200] or bundle
            raw_id = str(p.get("id") or "")
            store_id = int(raw_id) if raw_id.isascii() and raw_id.isdigit() and len(raw_id) <= 16 and int(raw_id) else None
            icon = p.get("icon") if isinstance(p.get("icon"), str) and p.get("icon").startswith("https://") else None
            version = str(p.get("version"))[:40] if p.get("version") else None
            genre = str(p.get("genre"))[:80] if p.get("genre") else None
            row = known.get(bundle)
            archived = known.get(f"archive:{store_id}") if store_id else None
            if archived and archived.source == "archive" and archived.store_id == store_id:
                if row is None:
                    # Настоящий bundle появился на Mac. Сохраняем UUID, подписи и приватность.
                    del known[archived.bundle_id]
                    archived.review_record = None
                    archived.bundle_id = bundle
                    known[bundle] = row = archived
                else:
                    # Вернулась старая запись станции с тем же ID. Сохраняем заметки обеих.
                    archived.in_history = False
            # Одинаковое название у разных разработчиков не доказывает идентичность.
            # Привязываем автоматически только по bundle, не переписываем исходную запись.
            ref = pool.get(bundle)
            if ref and store_id and ref.store_id and ref.store_id != store_id:
                ref = None
            is_bank = bool(ref.is_bank) if ref else _guess_bank(name, genre)
            category = (ref.category if ref else None) or ("Банки" if is_bank else None)
            if row is None:
                app_id = uuid4()
                # Совпало с пулом — показываем так же, как в пуле; прочие покупки (игры и т.п.) — скрытыми
                new_rows.append(InstallApp(
                    id=app_id, account_id=account_id, store_id=store_id, bundle_id=bundle, name=name,
                    in_history=True, history_checked_at=checked_at,
                    icon_url=(icon[:500] if icon else (ref.icon_url if ref else None)), version=version, genre=genre,
                    category=category, is_bank=is_bank, source="import", is_active=bool(ref and ref.is_active),
                    title=ref.title if ref else None, staff_label=ref.staff_label if ref else None,
                    search_aliases=ref.search_aliases if ref else None,
                    sort=(ref.sort if ref else 10000)))
                created_ids.append(app_id)
                known[bundle] = new_rows[-1]
                continue
            changed = row.in_history is not True
            row.in_history, row.history_checked_at = True, checked_at
            if row.name != name or (store_id and row.store_id != store_id):
                row.review_record = None
            if row.name != name:
                row.search_aliases = _previous_names(row.search_aliases, row.name, name)
            if store_id and row.store_id != store_id:
                row.in_store = None
                if row.store_id:
                    # A changed Store ID needs a fresh review before another sale.
                    row.is_active = False
            if row.source != "import":
                row.source = "import"
                changed = True
            for field, value in (("name", name), ("store_id", store_id), ("version", version), ("genre", genre),
                                 ("icon_url", icon[:500] if icon else None)):
                if value is not None and getattr(row, field) != value:
                    setattr(row, field, value)
                    changed = True
            if row.category is None and category:
                row.category = category
                changed = True
            if is_bank and not row.is_bank:
                row.is_bank = True
                changed = True
            if not row.icon_url and ref and ref.icon_url:
                row.icon_url = ref.icon_url
                changed = True
            updated += int(changed)
        if not seen:
            raise HTTPException(409, "В истории нет распознанных приложений")
        missing = 0
        for bundle, row in known.items():
            if row.source == "import" and bundle not in seen:
                row.in_history, row.history_checked_at = False, checked_at
                missing += 1
        if new_rows:
            uow.install_apps.session.add_all(new_rows)
        await uow.commit()
    logger.info("install_catalog_imported", account=str(account_id), total=len(purchases), created=len(created_ids), updated=updated)
    return ImportOut(total=len(purchases), created=len(created_ids), updated=updated, created_ids=created_ids, missing=missing)


# ═════════════════════════════════════════════════════════════════════════════
# Каталог
# ═════════════════════════════════════════════════════════════════════════════

@router.get("/catalog", response_model=list[AppOut], dependencies=ADMIN, summary="Каталог приложений")
async def list_catalog(account_id: UUID | None = None, only_active: bool = False, pool: bool = False) -> list[AppOut]:
    async with UnitOfWork() as uow:
        rows = await uow.install_apps.list_for(account_id=account_id, only_active=only_active, pool_only=pool)
        return [AppOut.model_validate(a) for a in rows]


@router.post("/catalog", response_model=AppOut, status_code=status.HTTP_201_CREATED, dependencies=ADMIN,
             summary="Добавить приложение (в общий пул или в каталог аккаунта)")
async def create_app(body: AppCreate) -> AppOut:
    async with UnitOfWork() as uow:
        if body.account_id is not None and not await uow.install_accounts.get_by_id(body.account_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Аккаунт не найден")
        if body.bundle_id.startswith("archive:"):
            raise HTTPException(422, "Укажите настоящий Bundle ID")
        if body.bundle_id in await uow.install_apps.by_bundle(body.account_id):
            where = "в каталоге аккаунта" if body.account_id else "в общем пуле"
            raise HTTPException(status.HTTP_409_CONFLICT, f"Это приложение уже есть {where}")
        app = await uow.install_apps.create(
            account_id=body.account_id, name=body.name, bundle_id=body.bundle_id, store_id=body.store_id,
            icon_url=body.icon_url, version=body.version, category=body.category, is_bank=body.is_bank,
            title=body.title, staff_label=body.staff_label, search_aliases=body.search_aliases,
            staff_note=body.staff_note, source="manual", is_active=body.is_active)
        await uow.commit()
        return AppOut.model_validate(app)


@router.post("/catalog/bulk", dependencies=ADMIN, summary="Показать или скрыть сразу несколько приложений")
async def bulk_catalog(body: AppBulkIn) -> dict:
    async with UnitOfWork() as uow:
        if body.is_active and any(a.source == "archive" for a in await uow.install_apps.get_many(body.ids)):
            raise HTTPException(422, "Карточки из файла доступны только в админке")
        changed = await uow.install_apps.set_active(body.ids, body.is_active)
        await uow.commit()
    return {"changed": changed}


@router.post("/catalog/from-store", response_model=AppOut, status_code=201, dependencies=ADMIN)
async def add_from_store(body: StoreAddIn) -> AppOut:
    """Add an Apple listing to the private catalog without claiming purchase history."""
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            result = await client.get(ITUNES_LOOKUP_URL, params={
                "id": str(body.store_id), "country": "ru", "entity": "software",
            })
            result.raise_for_status()
            rows = result.json().get("results") or []
    except (httpx.HTTPError, ValueError, AttributeError):
        raise HTTPException(502, "Нет ответа App Store. Попробуйте ещё раз.") from None
    item = next((r for r in rows if isinstance(r, dict) and r.get("trackId") == body.store_id
                 and r.get("kind") == "software"), None)
    if not item:
        raise HTTPException(404, "Приложение не найдено в App Store РФ. Для старых выпусков загрузите историю покупок.")
    bundle = str(item.get("bundleId") or "").strip()
    name = str(item.get("trackName") or "").strip()
    if not 3 <= len(bundle) <= 200 or bundle.startswith("archive:") or not name:
        raise HTTPException(422, "Apple не подтвердила название или идентификатор.")
    genre = str(item.get("primaryGenreName") or "")[:80] or None
    icon = str(item.get("artworkUrl512") or item.get("artworkUrl100") or "")
    async with UnitOfWork() as uow:
        account = await uow.install_accounts.get_by_id(body.account_id)
        if not account or not account.is_active:
            raise HTTPException(409, "Выберите активный каталог.")
        known = await uow.install_apps.by_bundle(body.account_id)
        if bundle in known or any(a.store_id == body.store_id and a.in_history is not False for a in known.values()):
            raise HTTPException(409, "Приложение уже есть. Найдите его по ID и нажмите карандаш.")
        app = await uow.install_apps.create(
            account_id=body.account_id, store_id=body.store_id, name=name[:200], bundle_id=bundle,
            icon_url=icon if icon.startswith("https://") and len(icon) <= 500 else None,
            genre=genre, is_bank=_guess_bank(name, genre), staff_label=(body.staff_label or "").strip() or None,
            source="manual", is_active=False, in_store=True, in_history=None)
        await uow.commit()
        return AppOut.model_validate(app)


@router.post("/catalog/check-store", response_model=StoreCheckOut, dependencies=ADMIN,
             summary="Сверить каталог с российским App Store: что там ещё есть, а чего уже нет")
async def check_store(body: StoreCheckIn) -> StoreCheckOut:
    async with UnitOfWork() as uow:
        apps = [a for a in await uow.install_apps.list_for(account_id=body.account_id) if a.store_id]
        found: dict[int, dict[str, Any]] = {}
        failed_ids: set[int] = set()
        ids = [int(a.store_id) for a in apps]
        async with httpx.AsyncClient(timeout=15.0) as client:
            for i in range(0, len(ids), ITUNES_CHUNK):
                chunk = ids[i:i + ITUNES_CHUNK]
                try:
                    res = await client.get(ITUNES_LOOKUP_URL, params={"id": ",".join(map(str, chunk)), "country": "ru", "entity": "software"})
                    res.raise_for_status()
                    for item in res.json().get("results") or []:
                        if isinstance(item.get("trackId"), int):
                            found[item["trackId"]] = item
                except (httpx.HTTPError, ValueError) as exc:
                    logger.warning("install_store_check_failed", error=str(exc), size=len(chunk))
                    failed_ids.update(chunk)
        in_store = removed = 0
        mismatches = 0
        for a in apps:
            sid = int(a.store_id)
            if sid in failed_ids:
                continue
            item = found.get(sid)
            # Не выдаём QR другого приложения даже при существующем числовом ID.
            if item and (a.source == "archive" or str(item.get("bundleId") or "").casefold() != a.bundle_id.casefold()):
                a.in_store = None
                mismatches += 1
                continue
            a.in_store = item is not None
            if item:
                in_store += 1
                icon = item.get("artworkUrl512") or item.get("artworkUrl100")
                if not a.icon_url and isinstance(icon, str) and icon.startswith("https://"):
                    a.icon_url = icon[:500]
                if not a.genre and isinstance(item.get("primaryGenreName"), str):
                    a.genre = item["primaryGenreName"][:80]
            else:
                removed += 1
        await uow.commit()
    return StoreCheckOut(checked=in_store + removed, in_store=in_store, removed=removed, failed=len(failed_ids) + mismatches)


@router.patch("/catalog/{app_id}", response_model=AppOut, dependencies=ADMIN)
async def patch_app(app_id: UUID, body: AppPatch) -> AppOut:
    data = body.model_dump(exclude_unset=True)
    async with UnitOfWork() as uow:
        app = await uow.install_apps.get_by_id(app_id)
        if not app:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Приложение не найдено")
        if app.source == "archive" and (data.get("is_active") or
                                        data.get("store_id", app.store_id) != app.store_id or
                                        data.get("name", app.name) != app.name):
            raise HTTPException(422, "Запись из файла приватна. Можно изменить подпись для сотрудников.")
        if "name" in data:
            name = (data["name"] or "").strip()
            if not name:
                raise HTTPException(422, "Укажите название в покупках")
            if app.source == "import" and app.name != name:
                raise HTTPException(422, "Имя из покупок обновляет станция. Измените название для сотрудников.")
            if app.name != name:
                data["search_aliases"] = _previous_names(data.get("search_aliases", app.search_aliases), app.name, name)
            data["name"] = name
        if "store_id" in data and data["store_id"] != app.store_id:
            data["in_store"] = None
        if "bundle_id" in data:
            new_bundle = (data["bundle_id"] or "").strip()
            if len(new_bundle) < 3 or (new_bundle.startswith("archive:") and app.source != "archive"):
                raise HTTPException(422, "Укажите Bundle ID")
            if new_bundle == app.bundle_id:
                data.pop("bundle_id")
            elif app.account_id is not None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Bundle ID приложения из истории покупок не меняется")
            elif new_bundle in await uow.install_apps.by_bundle(None):
                raise HTTPException(status.HTTP_409_CONFLICT, "Такой bundle ID уже есть в общем пуле")
            else:
                data["bundle_id"] = new_bundle
                data["in_store"] = None
        if any(k in data and data[k] != v for k, v in app.review_scope().items()):
            data["review_record"] = None
        if data:
            app = await uow.install_apps.update(app_id, **data)
            await uow.commit()
        return AppOut.model_validate(app)


@router.post("/catalog/{app_id}/review", response_model=AppOut)
async def review_app(app_id: UUID, body: PublisherReviewIn, admin: Admin = Depends(get_current_admin)) -> AppOut:
    """Private desk decision only. Does not change store availability or publication."""
    async with UnitOfWork() as uow:
        app = await uow.install_apps.session.scalar(select(InstallApp).where(InstallApp.id == app_id).with_for_update())
        if app is None:
            raise HTTPException(404, "Приложение не найдено")
        scope = app.review_scope()
        previous = (app.publisher_review or {}).get("at")
        if body.model_dump(mode="json", include=set(scope)) != scope or body.previous_at != previous:
            raise HTTPException(409, "Карточка изменилась. Обнови страницу и проверь её ещё раз.")
        if body.action == "confirmed" and not app.store_id:
            raise HTTPException(422, "Сначала уточни App Store ID приложения.")
        app.review_record = None if body.action == "reset" else {
            "scope": scope,
            "decision": {"status": body.action, "at": _now().isoformat(), "by": admin.username, "label": body.label},
        }
        result = AppOut.model_validate(app)
        await uow.commit()
        return result


@router.delete("/catalog/{app_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=ADMIN)
async def delete_app(app_id: UUID) -> Response:
    async with UnitOfWork() as uow:
        if not await uow.install_apps.delete(app_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Приложение не найдено")
        await uow.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ═════════════════════════════════════════════════════════════════════════════
# Настройки услуги
# ═════════════════════════════════════════════════════════════════════════════

@router.get("/settings", response_model=InstallsConfig, dependencies=ADMIN)
async def get_settings() -> InstallsConfig:
    async with UnitOfWork() as uow:
        return await _config(uow)


@router.put("/settings", response_model=InstallsConfig, dependencies=ADMIN)
async def put_settings(body: InstallsConfig) -> InstallsConfig:
    async with UnitOfWork() as uow:
        raw = await _raw_config(uow)
        data = body.model_dump(exclude={"staff_code_set"})
        if raw.get(STAFF_HASH_KEY):  # пароль менеджера хранится отдельно и не стирается при сохранении настроек
            data[STAFF_HASH_KEY] = raw[STAFF_HASH_KEY]
        await uow.site_settings.set(CONFIG_KEY, data)
        await uow.commit()
        cfg = await _config(uow)
    logger.info("installs_config_updated", storefront=body.storefront_enabled, price=body.price)
    return cfg


@router.post("/staff-code", response_model=InstallsConfig, dependencies=ADMIN,
             summary="Задать пароль менеджера для режима установки на /apps")
async def set_staff_code(body: StaffCodeIn) -> InstallsConfig:
    async with UnitOfWork() as uow:
        data = dict(await _raw_config(uow))
        data[STAFF_HASH_KEY] = get_password_hash(body.code)
        await uow.site_settings.set(CONFIG_KEY, data)
        await uow.commit()
        cfg = await _config(uow)
    logger.info("installs_staff_code_set")
    return cfg


@router.delete("/staff-code", response_model=InstallsConfig, dependencies=ADMIN,
               summary="Убрать пароль менеджера (режим установки на /apps выключается)")
async def clear_staff_code() -> InstallsConfig:
    async with UnitOfWork() as uow:
        data = dict(await _raw_config(uow))
        data.pop(STAFF_HASH_KEY, None)
        await uow.site_settings.set(CONFIG_KEY, data)
        await uow.commit()
        cfg = await _config(uow)
    return cfg


# ═════════════════════════════════════════════════════════════════════════════
# Заказы — админка
# ═════════════════════════════════════════════════════════════════════════════

@router.get("/orders", response_model=list[OrderOut], dependencies=ADMIN, summary="Заказы на установку")
async def list_orders(scope: str = Query("all", pattern="^(all|open)$"), limit: int = Query(200, ge=1, le=500),
                      brief: bool = Query(False, description="без журнала событий — для частого опроса списка")) -> list[OrderOut]:
    async with UnitOfWork() as uow:
        cfg = await _config(uow)
        accounts = await _accounts_map(uow)
        rows = await uow.install_orders.list_recent(limit, list(OPEN_STATUSES) if scope == "open" else None)
        out, dirty = [], False
        for row in rows:
            row, changed = await _expire(uow, row)
            dirty = dirty or changed
            if scope == "open" and row.status not in OPEN_STATUSES:
                continue
            item = await _order_out(row, cfg, accounts)
            if brief:
                item.events = []
            out.append(item)
        if dirty:
            await uow.commit()
        return out


@router.get("/orders/stats", response_model=OrderStatsOut, dependencies=ADMIN, summary="Сводка по заказам")
async def orders_stats() -> OrderStatsOut:
    now = _now()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)
    async with UnitOfWork() as uow:
        month = await uow.install_orders.since(month_start)
        counts = await uow.install_orders.status_counts()
        active = await uow.install_orders.list_recent(200, ["active"])
    # Установки на свой iPhone — не продажи: в заказы, приложения и выручку не считаем
    live = [o for o in month if o.status != "cancelled" and o.source != "own"]
    paid = [o for o in live if o.paid_at]
    return OrderStatsOut(
        orders_today=sum(1 for o in live if o.created_at >= day_start), orders_month=len(live),
        apps_month=sum(sum(1 for a in o.apps or [] if a.get("status") == "installed") for o in live),
        revenue_today=sum(o.price for o in paid if o.paid_at >= day_start), revenue_month=sum(o.price for o in paid),
        waiting=counts.get("new", 0), active=counts.get("active", 0), code_waiting=sum(1 for o in active if _code_waiting(o)),
    )


def _desk_snapshot(apps: list[InstallApp], selected: list[DeskRelease], account_id: UUID,
                   pool: dict[str, InstallApp]) -> list[dict[str, Any]]:
    # Bind a QR to the individual releases the manager saw, including the review revision.
    result = _order_apps(apps, pool)
    if len(apps) != len(selected):
        raise HTTPException(409, "Состав подборки изменился. Обновите страницу.")
    for app, item, snapshot in zip(apps, selected, result):
        review = app.publisher_review or {}
        if (app.account_id != account_id or review.get("status") == "hidden"
                or review.get("at") != item.review_at
                or (app.id, app.store_id, app.bundle_id, app.name) != (item.id, item.store_id, item.bundle_id, item.name)
                or (app.source == "manual" and app.in_store is not True)):
            raise HTTPException(409, "Данные приложения изменились. Обновите каталог и повторите выбор.")
        # A manually added store listing is not evidence of an account purchase.
        if app.source == "import" and app.in_history is True:
            snapshot["history_source"] = "import"
        elif app.source == "archive" and app.in_history is not False:
            snapshot["history_source"] = "archive"
        if item.service:
            if review.get("status") != "confirmed" or review.get("label") != item.service:
                raise HTTPException(409, "Подтвердите название приложения в каталоге.")
            snapshot["service"] = item.service
    return result


@router.post("/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED, summary="Оформить заказ в салоне")
async def create_order(body: OrderCreateIn, admin: Admin = Depends(get_current_admin)) -> OrderOut:
    async with UnitOfWork() as uow:
        cfg = await _config(uow)
        apps, account = await _pick_apps(uow, body.app_ids, public=False, want_account_id=body.account_id)
        if body.for_self:
            # Без Apple ID салона странице установки нечего показать — сразу говорим, что сделать
            if account is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    "Сначала добавьте Apple ID салона: «Настройки» → «Apple ID салона»"
                                    if not any(a.is_active for a in await uow.install_accounts.list_all())
                                    else "Выберите вверху, каким Apple ID салона ставить")
            if not account.is_active:
                raise HTTPException(status.HTTP_409_CONFLICT, "Этот Apple ID салона выключен — включите его в «Настройках»")
        pool = await uow.install_apps.by_bundle(None)
        if body.selection is not None:
            if not account or not account.is_active:
                raise HTTPException(409, "Выберите активный каталог.")
            snapshots = _desk_snapshot(apps, body.selection, account.id, pool)
        else:
            snapshots = _order_apps(apps, pool)
        order = await uow.install_orders.create(
            token=secrets.token_urlsafe(18), account_id=(account.id if account else None),
            account_label=(account.label if account else None), status="ready",
            mode="staff" if body.for_self else body.mode, source="own" if body.for_self else "admin",
            apps=snapshots,
            price=0 if body.for_self else body.price if body.price is not None else _price_for(cfg, len(apps)),
            customer_name=None if body.for_self else body.customer_name,
            customer_phone=None if body.for_self else body.customer_phone,
            note=body.note,
            created_by=admin.username, paid_at=_now() if body.paid or body.for_self else None,
            events=_events(None, "admin", f"Установка на свой iPhone: {len(apps)} прил." if body.for_self else f"Заказ оформлен: {len(apps)} прил."),
        )
        await uow.commit()
        return await _order_out(order, cfg, {account.id: account} if account else {})


async def _admin_order(uow: UnitOfWork, order_id: UUID) -> InstallOrder:
    order = await uow.install_orders.get_by_id(order_id)
    if not order:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заказ не найден")
    order, _ = await _expire(uow, order)
    return order


@router.get("/orders/{order_id}", response_model=OrderOut, dependencies=ADMIN)
async def get_order(order_id: UUID) -> OrderOut:
    async with UnitOfWork() as uow:
        order = await _admin_order(uow, order_id)
        await uow.commit()
        return await _order_out(order, await _config(uow), await _accounts_map(uow))


@router.post("/orders/{order_id}/action", response_model=OrderOut, dependencies=ADMIN, summary="Действие с заказом")
async def order_action(order_id: UUID, body: OrderActionIn) -> OrderOut:
    async with UnitOfWork() as uow:
        cfg = await _config(uow)
        order = await _admin_order(uow, order_id)
        now = _now()
        data: dict[str, Any] = {}
        act = body.action
        if act == "confirm_payment":
            if order.status == "cancelled":
                raise HTTPException(status.HTTP_409_CONFLICT, "Заказ отменён")
            data = {"paid_at": order.paid_at or now, "events": _events(order, "admin", "Оплата получена")}
            if order.status == "new":
                data["status"] = "ready"
        elif act == "start":
            if order.status not in ("new", "ready", "expired"):
                raise HTTPException(status.HTTP_409_CONFLICT, "Установку можно начать только у нового заказа")
            data = {"status": "active", "started_at": order.started_at or now,
                    "expires_at": now + timedelta(minutes=body.minutes or cfg.window_minutes),
                    "events": _events(order, "admin", "Установка начата")}
        elif act == "extend":
            if order.status not in ("active", "expired"):
                raise HTTPException(status.HTTP_409_CONFLICT, "Продлить можно только идущую или просроченную установку")
            base = order.expires_at if order.status == "active" and order.expires_at and order.expires_at > now else now
            minutes = body.minutes or 30
            data = {"status": "active", "started_at": order.started_at or now, "expires_at": base + timedelta(minutes=minutes),
                    "events": _events(order, "admin", f"Время продлено на {minutes} мин")}
        elif act == "done":
            if order.status == "cancelled":
                raise HTTPException(status.HTTP_409_CONFLICT, "Заказ отменён")
            data = {"status": "done", "finished_at": now, "events": _events(order, "admin", "Заказ закрыт")}
        elif act == "cancel":
            data = {"status": "cancelled", "finished_at": now, "events": _events(order, "admin", "Заказ отменён")}
        elif act == "reopen":
            if order.status not in ("done", "cancelled", "expired"):
                raise HTTPException(status.HTTP_409_CONFLICT, "Заказ и так открыт")
            data = {"status": "ready", "finished_at": None, "expires_at": None,
                    "code_requests": 0, "code_requested_at": None, "code_delivered_at": None,
                    "events": _events(order, "admin", "Заказ открыт заново")}
        elif act == "ack_help":
            if not _code_waiting(order):
                raise HTTPException(409, "Нет запроса помощи")
            data = {"code_delivered_at": now, "events": _events(order, "admin", "Сотрудник принял запрос помощи")}
        elif act == "reset_codes":
            data = {"code_requests": 0, "code_requested_at": None, "code_delivered_at": None,
                    "events": _events(order, "admin", "Счётчик запросов помощи сброшен")}
        elif act == "set_mode":
            if not body.mode:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Не указано, где идёт установка")
            data = {"mode": body.mode}
        if data.get("status") in ("done", "cancelled"):
            data["code_delivered_at"] = None
        order = await uow.install_orders.update(order_id, **data)
        await uow.commit()
        return await _order_out(order, cfg, await _accounts_map(uow))


def _set_app_status(order: InstallOrder, key: str, new_status: str) -> list[dict[str, Any]]:
    apps = [dict(a) for a in order.apps or []]
    for a in apps:
        if a.get("key") == key:
            a["status"] = new_status
            return apps
    raise HTTPException(status.HTTP_404_NOT_FOUND, "В заказе нет такого приложения")


@router.patch("/orders/{order_id}/apps/{key}", response_model=OrderOut, dependencies=ADMIN)
async def admin_mark_app(order_id: UUID, key: str, body: OrderAppPatch) -> OrderOut:
    async with UnitOfWork() as uow:
        order = await _admin_order(uow, order_id)
        order = await uow.install_orders.update(order_id, apps=_set_app_status(order, key, body.status))
        await uow.commit()
        return await _order_out(order, await _config(uow), await _accounts_map(uow))


@router.delete("/orders/{order_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=ADMIN)
async def delete_order(order_id: UUID) -> Response:
    async with UnitOfWork() as uow:
        if not await uow.install_orders.delete(order_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Заказ не найден")
        await uow.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ═════════════════════════════════════════════════════════════════════════════
# Публичная часть: витрина и страница заказа
# ═════════════════════════════════════════════════════════════════════════════

def catalog_winners(apps: list[InstallApp], active_accounts: set[UUID]) -> list[InstallApp]:
    """Одно приложение — одна запись. Приоритет: запись включённого Apple ID салона → запись общего
    пула → запись выключенного аккаунта. Видимость решает именно эта запись: если менеджер скрыл
    приложение у аккаунта, запись пула его обратно не «вытащит»."""
    def rank(a: InstallApp) -> int:
        if a.account_id is not None and a.account_id in active_accounts:
            return 2 if a.in_history is False else 3
        return 1 if a.account_id is None else 0
    best: dict[str, InstallApp] = {}
    for a in apps:
        cur = best.get(a.bundle_id)
        if cur is None or rank(a) > rank(cur):
            best[a.bundle_id] = a
    return [a for a in best.values()]


def catalog_visible(apps: list[InstallApp], active_accounts: set[UUID]) -> list[InstallApp]:
    out = [a for a in catalog_winners(apps, active_accounts)
           if a.is_active and a.source != "archive" and a.in_history is not False and (a.account_id is None or a.account_id in active_accounts)]
    out.sort(key=lambda a: (a.sort, (a.title or a.name).lower()))
    return out


@router.get("/public/catalog", response_model=PublicCatalogOut, summary="Витрина услуги и каталог приложений")
async def public_catalog() -> PublicCatalogOut:
    return await _catalog_for_viewer()


async def _catalog_for_viewer(staff: PublicStaffCheckIn | None = None, ip: str = "") -> PublicCatalogOut:
    async with UnitOfWork() as uow:
        cfg = await _staff_gate(uow, staff.code, ip) if staff else await _config(uow)
        apps: list[InstallApp] = []
        pool: dict[str, InstallApp] = {}
        if cfg.storefront_enabled or staff is not None:
            active = {a.id for a in await uow.install_accounts.list_all() if a.is_active}
            rows = list(await uow.install_apps.list_for())
            pool = {a.bundle_id: a for a in rows if a.account_id is None}
            apps = catalog_visible(rows, active)
    def _out(a: InstallApp) -> PublicCatalogApp:
        category, is_bank, icon = _pool_meta(a, pool)
        return PublicCatalogApp(id=a.id, name=a.title or a.name, bundle_id=a.bundle_id, icon_url=icon,
                                version=a.version, genre=a.genre, category=category, is_bank=is_bank)
    return PublicCatalogOut(
        enabled=cfg.storefront_enabled, requests_enabled=cfg.storefront_enabled and cfg.requests_enabled,
        staff_mode=cfg.staff_code_set, show_price=cfg.show_price, page_title=cfg.page_title, page_subtitle=cfg.page_subtitle,
        price=cfg.price, bulk_price=cfg.bulk_price,
        bulk_min=cfg.bulk_min, window_minutes=cfg.window_minutes, support_phone=cfg.support_phone,
        support_telegram=cfg.support_telegram,
        apps=[_out(a) for a in apps],
    )


@router.post("/public/orders", response_model=PublicOrderCreatedOut, status_code=status.HTTP_201_CREATED,
             summary="Заявка с сайта")
async def public_create_order(body: PublicOrderCreateIn, request: Request, background: BackgroundTasks) -> PublicOrderCreatedOut:
    ip = _client_ip(request)
    now = time.time()
    hits = [t for t in PUBLIC_CREATE_HITS.get(ip, []) if now - t < 3600]
    if len(hits) >= PUBLIC_CREATE_LIMIT:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Слишком много заявок с этого адреса. Попробуйте позже или позвоните нам.")
    async with UnitOfWork() as uow:
        cfg = await _config(uow)
        if not (cfg.storefront_enabled and cfg.requests_enabled):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Заказ через сайт сейчас не принимается — приходите в салон")
        apps, account = await _pick_apps(uow, body.app_ids, public=True)
        order = await uow.install_orders.create(
            token=secrets.token_urlsafe(18), account_id=(account.id if account else None),
            account_label=(account.label if account else None), status="new",
            mode="self", source="site", apps=_order_apps(apps, await uow.install_apps.by_bundle(None)), price=_price_for(cfg, len(apps)),
            customer_name=body.name, customer_phone=body.phone,
            events=_events(None, "customer", f"Заявка с сайта: {len(apps)} прил."),
        )
        await uow.commit()
    hits.append(now)
    PUBLIC_CREATE_HITS[ip] = hits
    if len(PUBLIC_CREATE_HITS) > 5000:  # счётчик в памяти не растёт бесконечно
        for key in [k for k, v in PUBLIC_CREATE_HITS.items() if not v or now - v[-1] > 3600]:
            PUBLIC_CREATE_HITS.pop(key, None)
    background.add_task(_push, "Новая заявка: приложения на iPhone",
                        f"№{order.number} · {body.name} · {len(apps)} прил. · {order.price} ₽", order)
    return PublicOrderCreatedOut(number=order.number, token=order.token)


async def _staff_gate(uow: UnitOfWork, code: str, ip: str) -> InstallsConfig:
    if not _staff_allowed(ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Слишком много попыток. Подождите несколько минут.")
    cfg = await _config(uow)
    if not cfg.staff_code_set:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Режим сотрудника не настроен")
    if not await _verify_staff(uow, code.strip()):
        _staff_fail(ip)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный пароль менеджера")
    STAFF_TRY_HITS.pop(ip, None)
    return cfg


@router.post("/public/staff/catalog", response_model=PublicCatalogOut)
async def staff_catalog(body: PublicStaffCheckIn, request: Request, response: Response) -> PublicCatalogOut:
    response.headers["Cache-Control"] = "no-store"
    return await _catalog_for_viewer(body, _client_ip(request))


@router.post("/public/staff/check", status_code=status.HTTP_204_NO_CONTENT,
             summary="Режим сотрудника: проверить пароль менеджера")
async def public_staff_check(body: PublicStaffCheckIn, request: Request) -> Response:
    async with UnitOfWork() as uow:
        await _staff_gate(uow, body.code, _client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/public/staff/order", response_model=PublicOrderCreatedOut, status_code=status.HTTP_201_CREATED,
             summary="Режим сотрудника: менеджер ввёл пароль и начинает установку выбранного")
async def public_staff_order(body: PublicStaffOrderIn, request: Request) -> PublicOrderCreatedOut:
    async with UnitOfWork() as uow:
        cfg = await _staff_gate(uow, body.code, _client_ip(request))
        apps, account = await _pick_apps(uow, body.app_ids, public=True, want_account_id=body.account_id)
        if account is None and not await uow.install_accounts.list_all():
            raise HTTPException(status.HTTP_409_CONFLICT, "Сначала добавьте Apple ID салона в админке (раздел «Приложения» → «Каталог»).")
        order = await uow.install_orders.create(
            token=secrets.token_urlsafe(18), account_id=(account.id if account else None),
            account_label=(account.label if account else None), status="ready",
            mode="staff", source="site", apps=_order_apps(apps, await uow.install_apps.by_bundle(None)), price=_price_for(cfg, len(apps)),
            created_by="сотрудник (сайт)", paid_at=_now(),
            events=_events(None, "admin", f"Установка из режима сотрудника: {len(apps)} прил."),
        )
        await uow.commit()
    return PublicOrderCreatedOut(number=order.number, token=order.token)


async def _public_order(uow: UnitOfWork, token: str) -> InstallOrder:
    order = await uow.install_orders.get_by_token(token) if 16 <= len(token) <= 40 else None
    if not order:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заказ не найден. Проверьте ссылку.")
    order, changed = await _expire(uow, order)
    if changed:
        await uow.commit()
    return order


async def _public_out(uow: UnitOfWork, order: InstallOrder, response: Response) -> PublicOrderOut:
    response.headers["Cache-Control"] = "no-store"
    cfg = await _config(uow)
    apps = order.apps or []
    has_history = any(a.get("history_source") in ("archive", "import") for a in apps)
    account = (await uow.install_accounts.get_by_id(order.account_id)
               if order.status == "active" and order.account_id and (order.mode == "staff" or has_history) else None)
    hint = None
    if has_history and order.mode == "self" and account and account.is_active:
        login, _, domain = account.apple_id.partition("@")
        if login and domain:
            hint = login[:min(2, len(login)-1)] + "***@" + domain
    since_request = (_now() - order.code_requested_at).total_seconds() if order.code_requested_at else None
    retry_in = max(0, int(CODE_REQUEST_GAP_SECONDS - since_request)) if since_request is not None else 0
    return PublicOrderOut(
        number=order.number, status=order.status, mode=order.mode,
        apps=[{k: a.get(k) for k in ("key", "bundle_id", "store_id", "name", "purchase_name", "icon_url", "version", "status", "in_store", "service", "history_source")} for a in apps],
        price=order.price, paid=order.paid_at is not None, created_at=order.created_at, expires_at=order.expires_at,
        seconds_left=_seconds_left(order), window_minutes=cfg.window_minutes,
        apple_id=(account.apple_id if account and order.mode == "staff" else None),
        history_account_hint=hint,
        code=PublicCodeState(requests=order.code_requests, limit=cfg.code_limit, waiting=_code_waiting(order),
                             value=None, age_seconds=None,
                             fresh_seconds=0, retry_in=retry_in),
        payment_text=cfg.payment_text if order.status == "new" else "",
        support_phone=cfg.support_phone, support_telegram=cfg.support_telegram, rating=order.rating,
    )


@router.get("/public/orders/{token}", response_model=PublicOrderOut, summary="Страница заказа")
async def public_get_order(token: str, response: Response) -> PublicOrderOut:
    async with UnitOfWork() as uow:
        return await _public_out(uow, await _public_order(uow, token), response)


@router.post("/public/orders/{token}/start", response_model=PublicOrderOut, summary="Покупатель начал установку")
async def public_start(token: str, response: Response) -> PublicOrderOut:
    async with UnitOfWork() as uow:
        order = await _public_order(uow, token)
        if order.status == "ready":
            cfg = await _config(uow)
            now = _now()
            order = await uow.install_orders.update(order.id, status="active", started_at=now,
                                                    expires_at=now + timedelta(minutes=cfg.window_minutes),
                                                    events=_events(order, "customer", "Установка начата"))
            await uow.commit()
        elif order.status != "active":
            raise HTTPException(status.HTTP_409_CONFLICT, {
                "new": "Заказ ещё не подтверждён менеджером",
                "expired": "Время на установку вышло — попросите менеджера продлить",
                "done": "Заказ уже завершён", "cancelled": "Заказ отменён",
            }.get(order.status, "Сейчас начать нельзя"))
        return await _public_out(uow, order, response)


@router.post("/public/orders/{token}/code", response_model=PublicOrderOut, summary="Покупатель просит помощи со входом")
async def public_request_code(token: str, response: Response, background: BackgroundTasks) -> PublicOrderOut:
    async with UnitOfWork() as uow:
        order = await _public_order(uow, token)
        cfg = await _config(uow)
        if order.status != "active":
            raise HTTPException(status.HTTP_409_CONFLICT, "Помощь доступна во время установки")
        if _code_waiting(order):
            return await _public_out(uow, order, response)
        if order.code_requests >= cfg.code_limit:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Попытки закончились — свяжитесь с менеджером, он выдаст ещё")
        now = _now()
        if order.code_requested_at and (now - order.code_requested_at).total_seconds() < CODE_REQUEST_GAP_SECONDS:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Помощь уже запрошена — подождите несколько секунд")
        order = await uow.install_orders.update(order.id, code_requests=order.code_requests + 1, code_requested_at=now,
                                                events=_events(order, "customer", "Покупатель просит помощи со входом"))
        await uow.commit()
        background.add_task(_push, f"Заказ №{order.number}: нужна помощь",
                            "Покупателю нужна помощь со входом в App Store. Откройте заказ.", order)
        return await _public_out(uow, order, response)


@router.post("/public/orders/{token}/apps/{key}", response_model=PublicOrderOut, summary="Покупатель отметил приложение")
async def public_mark_app(token: str, key: str, body: PublicAppDoneIn, response: Response) -> PublicOrderOut:
    async with UnitOfWork() as uow:
        order = await _public_order(uow, token)
        if order.status != "active":
            raise HTTPException(status.HTTP_409_CONFLICT, "Заказ сейчас не в работе")
        order = await uow.install_orders.update(order.id, apps=_set_app_status(order, key, "installed" if body.done else "pending"))
        await uow.commit()
        return await _public_out(uow, order, response)


@router.post("/public/orders/{token}/finish", response_model=PublicOrderOut, summary="Покупатель закончил и вернул свой аккаунт")
async def public_finish(token: str, body: PublicFinishIn, response: Response) -> PublicOrderOut:
    async with UnitOfWork() as uow:
        order = await _public_order(uow, token)
        data: dict[str, Any] = {}
        if order.status == "active":
            done = sum(1 for a in order.apps or [] if a.get("status") == "installed")
            data = {"status": "done", "finished_at": _now(),
                    "events": _events(order, "customer", f"Покупатель завершил установку: {done} из {len(order.apps or [])}")}
            data["code_delivered_at"] = None
        elif order.status != "done":
            raise HTTPException(status.HTTP_409_CONFLICT, "Заказ сейчас не в работе")
        if body.rating is not None:
            data["rating"] = body.rating
        if body.text:
            data["feedback"] = body.text
        if data:
            order = await uow.install_orders.update(order.id, **data)
            await uow.commit()
        return await _public_out(uow, order, response)
