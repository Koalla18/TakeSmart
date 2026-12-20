"""Каталог приложений и наборы TakeSmart. Никаких обращений к Apple или выдачи доступа."""
from __future__ import annotations

from os import getenv
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from src.app.core.config import settings
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator
from sqlalchemy import text

from src.app.api.admin.endpoints import get_current_admin
from src.app.core.app_catalog import APPS, UNIT_PRICE
from src.app.database.unit_of_work import UnitOfWork

router = APIRouter(prefix="/app-bundles", tags=["App bundles"])
async def owner_only(response: Response, admin=Depends(get_current_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    owner = getenv("APPDOSTUP_OWNER", settings.ADMIN_USERNAME).strip()
    if not owner or admin.username != owner:
        raise HTTPException(403, "Раздел доступен только владельцу")
    return admin


ADMIN = [Depends(owner_only)]
KEY = "app_bundles_v1"


class Bundle(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: UUID
    name: str = Field(min_length=1, max_length=64, pattern=r"^[^\x00-\x1f\x7f]+$")
    app_ids: list[str] = Field(min_length=2, max_length=len(APPS))
    price: StrictInt = Field(gt=0)
    published: StrictBool

    @model_validator(mode="after")
    def check_contents(self) -> Bundle:
        if len(set(self.app_ids)) != len(self.app_ids) or set(self.app_ids).difference(APPS):
            raise ValueError("Нужны разные приложения из каталога")
        if self.price >= UNIT_PRICE * len(self.app_ids):
            raise ValueError("Цена набора должна быть ниже суммы по отдельности")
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


def _catalog(settings: BundleSettings) -> AdminCatalog:
    return AdminCatalog(
        unit_price=UNIT_PRICE,
        apps=[Card(id=key, name=app.name, category=app.category, aliases=app.aliases) for key, app in APPS.items()],
        **settings.model_dump(),
    )


async def _read(uow: UnitOfWork) -> BundleSettings:
    raw = await uow.site_settings.get(KEY)
    return BundleSettings(revision=0, bundles=[]) if raw is None else BundleSettings.model_validate(raw)


@router.get("", response_model=Catalog, dependencies=ADMIN)
async def public_catalog() -> Catalog:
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
