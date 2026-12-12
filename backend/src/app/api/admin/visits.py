"""Журнал заявок на визиты. Публично отдаются только файлы экрана входа."""
import re
from calendar import monthrange
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.app.api.admin.endpoints import get_current_admin
from src.app.database.models.product import Product
from src.app.database.models.product_variant import ProductVariant
from src.app.database.models.trade_in_offer import TradeInOffer
from src.app.database.models.visit import Visit
from src.app.database.session import get_db
from src.app.schemas.visit import (
    Suggestion, VisitEdit, VisitInput, VisitOut, VisitPage, VisitSearch, VisitStatus,
)

router = APIRouter(prefix="/visits", tags=["Заявки на визит"])
assets = Path(__file__).resolve().parents[2] / "visits"
headers = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
}


@router.get("", include_in_schema=False)
async def visit_page():
    return FileResponse(assets / "index.html", headers=headers)


@router.get("/embedded", include_in_schema=False)
async def embedded_page():
    # Only the admin tab may frame the journal, and only from the same origin.
    policy = headers["Content-Security-Policy"].replace("frame-ancestors 'none'", "frame-ancestors 'self'")
    return FileResponse(assets / "index.html", headers={**headers, "Content-Security-Policy": policy})


# Расширения .js и .css на витрине перехватывает статический location nginx.
@router.get("/style", include_in_schema=False)
async def visit_style():
    return FileResponse(assets / "visits.css", media_type="text/css", headers=headers)


@router.get("/script", include_in_schema=False)
async def visit_script():
    return FileResponse(assets / "visits.js", media_type="text/javascript", headers=headers)


def private_response(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


api = APIRouter(dependencies=[Depends(get_current_admin), Depends(private_response)])

_ALIASES = {
    "айфон": "iphone", "айпад": "ipad", "макбук": "macbook", "мак": "mac",
    "про": "pro", "макс": "max", "эйр": "air", "плюс": "plus",
}


def _model_query(query: str) -> tuple[list[str], str | None]:
    # Одинаково разбираем «18про макс», «18 ProMax» и «айфон18 пм».
    text = re.sub(r"[-,]+", " ", query.lower())
    text = re.sub(r"(iphone|айфон)(?=\d)", r"\1 ", text)
    text = re.sub(r"(?<=\d)(?=pro|про|пм|pm)", " ", text)
    text = re.sub(r"\b(?:(?:про|pro)\s*(?:макс|max)|пм|pm)\b", "pro max", text)
    tokens = [_ALIASES.get(word, word) for word in text.split()[:8]]
    # В названии MacBook Pro число может означать объём памяти, а Max — чип.
    match = re.match(r"^(?:iphone )?(\d{2}) pro max(?: |$)", " ".join(tokens))
    return tokens, match[1] if match else None


@api.get("/suggest", response_model_exclude_unset=True)
async def suggest(
    q: str = Query(min_length=1, max_length=100),
    trade_in: bool = False,
    db: AsyncSession = Depends(get_db),
) -> list[Suggestion]:
    tokens, generation = _model_query(q)
    if not tokens:
        return []

    def matches(name):
        if generation:
            yield name.icontains("iphone")
        for token in tokens:
            yield name.icontains(token, autoescape=True)

    def relevance(name):
        phrase = f"iphone {generation} pro max" if generation else " ".join(tokens)
        return case((name.icontains(phrase, autoescape=True), 0), else_=1)

    if trade_in:
        offers = await db.execute(
            select(TradeInOffer.name, func.min(TradeInOffer.min_price), func.max(TradeInOffer.max_price)).where(
                TradeInOffer.is_active,
                *matches(TradeInOffer.name),
            ).group_by(TradeInOffer.name).order_by(relevance(TradeInOffer.name), TradeInOffer.name).limit(10)
        )
        return [Suggestion(name=name, price=None, min_price=low, max_price=high)
                for name, low, high in offers]

    variant = ProductVariant
    label = Product.name + func.coalesce(" — " + variant.name, "")
    price = func.coalesce(variant.discount_price, variant.price, Product.discount_price, Product.price)
    rows = await db.execute(
        select(label, price, relevance(label).label("priority"))
        .outerjoin(variant, and_(variant.product_id == Product.id, variant.is_active))
        .where(Product.is_active, *matches(label))
        .distinct().order_by("priority", label, price).limit(64 if generation else 12)
    )
    return [Suggestion(name=name, price=value) for name, value, _ in rows]


# Не передаём телефоны в URL и логи доступа.
@api.post("/search", response_model_exclude_unset=True)
async def search(body: VisitSearch, db: AsyncSession = Depends(get_db)) -> VisitPage:
    text = body.query.strip()
    filters = []
    if text:
        digits = "".join(c for c in text if c.isdigit())
        fields = (Visit.model, Visit.trade_in_model, Visit.visitor, Visit.note)
        matches = [field.icontains(text, autoescape=True) for field in fields]
        if digits and all(c in "+() -." or c.isdigit() for c in text):
            if len(digits) == 4:
                matches.append(Visit.phone.endswith(digits))
            elif len(digits) == 11 and digits[0] in "78":
                matches.append(Visit.phone.in_([digits[1:], "7" + digits[1:], "8" + digits[1:]]))
            else:
                matches.append(Visit.phone.contains(digits))
        filters.append(or_(*matches))

    # Метки календаря учитывают поиск и вкладку, но не выбранный день и страницу списка.
    calendar = {}
    if body.calendar_month:
        month = body.calendar_month
        first = month.replace(day=1)
        last = month.replace(day=monthrange(month.year, month.month)[1])
        status = Visit.completed_at.is_not(None) if body.completed else Visit.completed_at.is_(None)
        days = await db.scalars(
            select(Visit.visit_date)
            .where(*filters, status, Visit.visit_date.between(first, last))
            .distinct().order_by(Visit.visit_date)
        )
        calendar["days"] = days.all()
    if body.visit_date:
        filters.append(Visit.visit_date == body.visit_date)

    active, completed = (await db.execute(
        select(func.count().filter(Visit.completed_at.is_(None)), func.count(Visit.completed_at))
        .where(*filters)
    )).one()
    if body.completed:
        filters.append(Visit.completed_at.is_not(None))
        order = [Visit.completed_at.desc()]
    else:
        filters.append(Visit.completed_at.is_(None))
        order = [Visit.visit_date.asc().nulls_last(), Visit.visit_time.asc().nulls_last()]
    items = await db.scalars(
        select(Visit).where(*filters).order_by(*order, Visit.created_at.desc(), Visit.id)
        .offset(body.offset).limit(body.limit)
    )
    return VisitPage(items=items.all(), active=active, completed=completed, **calendar)


@api.post("/entries", response_model=VisitOut, status_code=201)
async def create(body: VisitInput, db: AsyncSession = Depends(get_db)):
    visit = Visit(**body.model_dump())
    db.add(visit)
    await db.commit()
    return visit


async def _for_edit(db: AsyncSession, visit_id: UUID, version: int) -> Visit:
    visit = await db.scalar(select(Visit).where(Visit.id == visit_id).with_for_update())
    if visit is None:
        raise HTTPException(404, "Заявка не найдена")
    if visit.version != version:
        raise HTTPException(409, "Заявка уже изменилась. Откройте её заново и проверьте данные.")
    visit.version += 1
    return visit


@api.put("/entries/{visit_id}", response_model=VisitOut)
async def edit(visit_id: UUID, body: VisitEdit, db: AsyncSession = Depends(get_db)):
    visit = await _for_edit(db, visit_id, body.version)
    values = body.model_dump(exclude={"version"})
    # Старые вкладки не передают оценку. Сохраняем её для того же устройства.
    if "trade_in_estimate" not in body.model_fields_set and body.trade_in_model == visit.trade_in_model:
        values.pop("trade_in_estimate")
    for field, value in values.items():
        setattr(visit, field, value)
    await db.commit()
    return visit


@api.patch("/entries/{visit_id}/status", response_model=VisitOut)
async def change_status(visit_id: UUID, body: VisitStatus, db: AsyncSession = Depends(get_db)):
    visit = await _for_edit(db, visit_id, body.version)
    visit.completed_at = datetime.now(timezone.utc) if body.completed else None
    await db.commit()
    return visit


router.include_router(api)
