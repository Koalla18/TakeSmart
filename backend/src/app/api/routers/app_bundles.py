"""Витрина по прямой ссылке и закрытые настройки наборов TakeSmart."""
from __future__ import annotations

from base64 import b64decode
from io import BytesIO
from os import getenv
from typing import Literal

from PIL import Image
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator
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


class BundleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=0)
    bundles: list[Bundle] = Field(max_length=100)

    @model_validator(mode="after")
    def check_unique(self) -> BundleSettings:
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
        saved = BundleSettings(revision=current.revision + 1, bundles=body.bundles)
        await uow.site_settings.set(KEY, saved.model_dump(mode="json"))
        await uow.commit()
    return _catalog(saved)
