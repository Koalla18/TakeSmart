"""Витрина по прямой ссылке и закрытые настройки наборов TakeSmart."""
from __future__ import annotations

import re
from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from os import getenv
from time import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator
from sqlalchemy import text

from src.app.api.admin.endpoints import get_current_admin
from src.app.core.app_catalog import APPS, UNIT_PRICE
from src.app.core.config import settings
from src.app.api.routers.appdostup import router as partner_router
from src.app.database.unit_of_work import UnitOfWork

router = APIRouter(prefix="/app-bundles", tags=["App bundles"])


async def owner_only(response: Response, admin=Depends(get_current_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    owner = getenv("APPDOSTUP_OWNER", settings.ADMIN_USERNAME).strip()
    if not owner or admin.username != owner:
        raise HTTPException(403, "Раздел доступен только владельцу")
    return admin


ADMIN = [Depends(owner_only)]
router.include_router(partner_router, dependencies=ADMIN)
KEY = "app_bundles_v1"


class Bundle(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: UUID
    name: str = Field(min_length=1, max_length=64, pattern=r"^[^\x00-\x1f\x7f]+$")
    app_ids: list[str] = Field(min_length=2, max_length=len(APPS))
    price: StrictInt = Field(gt=0)
    published: StrictBool
    theme: Literal["gold", "ocean", "lilac"] = "gold"
    banner: str | None = Field(default=None, max_length=155000)

    @model_validator(mode="after")
    def check_contents(self) -> Bundle:
        if len(set(self.app_ids)) != len(self.app_ids) or set(self.app_ids).difference(APPS):
            raise ValueError("Нужны разные приложения из каталога")
        if self.price >= UNIT_PRICE * len(self.app_ids):
            raise ValueError("Цена набора должна быть ниже суммы по отдельности")
        if self.banner is not None:
            try:
                prefix, payload = self.banner.split(",", 1)
                if prefix != "data:image/jpeg;base64":
                    raise ValueError
                with Image.open(BytesIO(b64decode(payload, validate=True)), formats=["JPEG"]) as img:
                    if img.size != (960, 400):
                        raise ValueError
                    img.verify()
            except (ValueError, OSError, Image.DecompressionBombError) as exc:
                raise ValueError("Неверный формат баннера") from exc
        return self


class PromoCode(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-zА-Яа-яЁё0-9_-]+$")

    @field_validator("code")
    @classmethod
    def normalize(cls, value: str) -> str:
        return value.upper()


class Promotion(PromoCode):
    kind: Literal["percent", "rub"]
    value: StrictInt = Field(gt=0, le=UNIT_PRICE * len(APPS))
    enabled: StrictBool

    @model_validator(mode="after")
    def percent_limit(self):
        if self.kind == "percent" and self.value > 100:
            raise ValueError("Скидка не может превышать 100%")
        return self


class Basket(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    singles: list[str] = Field(max_length=len(APPS))
    packs: list[UUID] = Field(max_length=len(APPS) // 2)


class PromoCart(Basket, PromoCode):
    pass


class DraftCart(Basket):
    promo: PromoCode | None = None


class BundleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=0)
    bundles: list[Bundle] = Field(max_length=100)
    promos: list[Promotion] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def check_unique(self) -> BundleSettings:
        if len({p.code for p in self.promos}) != len(self.promos):
            raise ValueError("Промокоды не должны повторяться")
        if len({b.id for b in self.bundles}) != len(self.bundles):
            raise ValueError("Наборы не должны повторяться")
        live = [b for b in self.bundles if b.published]
        if len({frozenset(b.app_ids) for b in live}) != len(live):
            raise ValueError("Набор с таким составом уже опубликован")
        return self


class Card(BaseModel):
    id: str
    name: str
    category: str
    aliases: str


class Catalog(BaseModel):
    unit_price: int
    apps: list[Card]
    bundles: list[Bundle]


class AdminCatalog(Catalog):
    revision: int
    partner_configured: bool
    promos: list[Promotion]


def _catalog(settings: BundleSettings) -> AdminCatalog:
    return AdminCatalog(
        unit_price=UNIT_PRICE,
        partner_configured=bool(getenv("APPDOSTUP_API_KEY", "").strip()),
        apps=[Card(id=key, name=app.name, category=app.category, aliases=app.aliases) for key, app in APPS.items()],
        **settings.model_dump(),
    )


async def _read(uow: UnitOfWork) -> BundleSettings:
    raw = await uow.site_settings.get(KEY)
    return BundleSettings(revision=0, bundles=[]) if raw is None else BundleSettings.model_validate(raw)


@router.get("/owner", dependencies=ADMIN)
async def owner_access() -> dict[str, bool]:
    return {"owner": True}


@router.get("", response_model=Catalog)
async def public_catalog(response: Response) -> Catalog:
    # Unlisted retail catalog. Never include drafts, configuration or partner pricing.
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    async with UnitOfWork() as uow:
        catalog = _catalog(await _read(uow))
    return Catalog(unit_price=catalog.unit_price, apps=catalog.apps,
                   bundles=[b for b in catalog.bundles if b.published])


@router.get("/admin", dependencies=ADMIN)
async def admin_catalog() -> AdminCatalog:
    async with UnitOfWork() as uow:
        return _catalog(await _read(uow))


LIMIT_KEY = "appcart:window"
DRAFT_PREFIX = "appcart:order:"
DRAFT_TTL = 24 * 60 * 60


async def _limit(request: Request, operation: str):
    # Share the quota across replicas. Count failed code checks even when pricing rolls back.
    # Use the ASGI peer, never take an IP from an arbitrary forwarded header.
    peer = request.client.host if request.client else "unknown"
    peer = sha256(peer.encode()).hexdigest()[:24]
    key = LIMIT_KEY + ":" + operation
    per_peer, overall = (12, 120) if operation == "promo" else (8, 60)
    async with UnitOfWork() as uow:
        await uow.site_settings.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
        )
        now = int(time())
        entries = [row for row in (await uow.site_settings.get(key) or []) if row[0] > now - 60]
        if len(entries) >= overall or sum(row[1] == peer for row in entries) >= per_peer:
            raise HTTPException(429, "Слишком много попыток. Подождите минуту.",
                                headers={"Retry-After": "60", "Cache-Control": "no-store"})
        await uow.site_settings.set(key, entries + [[now, peer]])
        await uow.commit()


def _price(body: Basket, settings: BundleSettings, code: str | None):
    live = {b.id: b for b in settings.bundles if b.published}
    invalid = HTTPException(409, "Состав корзины изменился. Обновите страницу.")
    seen = set(body.singles)
    if len(seen) != len(body.singles) or seen.difference(APPS):
        raise invalid
    subtotal = len(seen) * UNIT_PRICE
    lines = []
    for pack_id in body.packs:
        pack = live.get(pack_id)
        if not pack or seen.intersection(pack.app_ids):
            raise invalid
        seen.update(pack.app_ids)
        subtotal += pack.price
        lines.append({"name": pack.name, "price": pack.price, "apps": [APPS[a].name for a in pack.app_ids]})
    if not seen:
        raise invalid
    lines.extend({"name": APPS[a].name, "price": UNIT_PRICE, "apps": []} for a in body.singles)
    discount = 0
    if code is not None:
        promo = next((p for p in settings.promos if p.enabled and p.code == code), None)
        if not promo:
            raise HTTPException(400, "Промокод не найден или отключён", headers={"Cache-Control": "no-store"})
        discount = min(promo.value, subtotal) if promo.kind == "rub" else (subtotal * promo.value + 50) // 100
        if not discount:
            raise HTTPException(400, "Скидка меньше рубля. Добавьте приложение.")
    return {"code": code, "subtotal": subtotal, "discount": discount, "total": subtotal - discount}, lines


@router.post("/promo")
async def apply_promo(body: PromoCart, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    await _limit(request, "promo")
    async with UnitOfWork() as uow:
        quote, _ = _price(body, await _read(uow), body.code)
    return quote


@router.post("/drafts")
async def create_draft(body: DraftCart, request: Request, response: Response):
    """Unpaid inquiry only. Never contact the partner or accept a client-supplied price."""
    response.headers["Cache-Control"] = "no-store"
    await _limit(request, "draft")
    if body.promo:
        await _limit(request, "promo")
    async with UnitOfWork() as uow:
        quote, lines = _price(body, await _read(uow), body.promo.code if body.promo else None)
        number = uuid4().hex[:16].upper()
        now = int(time())
        receipt = {"number": number, "created_at": now, "status": "unpaid", "lines": lines, **quote}
        # Only short-lived, non-PII drafts use this private namespace. Purge on the next write.
        await uow.site_settings.session.execute(text(
            "DELETE FROM site_settings WHERE key LIKE 'appcart:order:%' "
            "AND updated_at < now() - interval '24 hours'"
        ))
        await uow.site_settings.set(DRAFT_PREFIX + number, {"cart": body.model_dump(mode="json"), "receipt": receipt})
        await uow.commit()
    return receipt


@router.get("/drafts/{number}", dependencies=ADMIN)
async def check_draft(number: str):
    number = number.upper()
    missing = HTTPException(404, "Заказ не найден или прошло больше суток.")
    if not re.fullmatch(r"[A-F0-9]{16}", number):
        raise missing
    async with UnitOfWork() as uow:
        stored = await uow.site_settings.get(DRAFT_PREFIX + number)
        if not stored or stored["receipt"]["created_at"] <= time() - DRAFT_TTL:
            raise missing
        receipt = stored["receipt"]
        body = DraftCart.model_validate(stored["cart"])
        settings = await _read(uow)
        try:
            quote, lines = _price(body, settings, body.promo.code if body.promo else None)
            current = lines == receipt["lines"] and all(receipt[k] == v for k, v in quote.items())
        except HTTPException:
            current = False
    return {**receipt, "current": current}


@router.put("/admin", dependencies=ADMIN)
async def save_bundles(body: BundleSettings) -> AdminCatalog:
    async with UnitOfWork() as uow:
        # Блокировка до конца транзакции защищает и самое первое сохранение,
        # когда строки в site_settings ещё нет.
        await uow.site_settings.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": KEY}
        )
        current = await _read(uow)
        if body.revision != current.revision:
            raise HTTPException(409, "Наборы изменились. Обновите список перед сохранением.")
        saved = BundleSettings(revision=current.revision + 1, bundles=body.bundles,
                               promos=body.promos if "promos" in body.model_fields_set else current.promos)
        await uow.site_settings.set(KEY, saved.model_dump(mode="json"))
        await uow.commit()
    return _catalog(saved)
