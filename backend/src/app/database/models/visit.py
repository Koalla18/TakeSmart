"""Договорённости о визитах в магазин. Склад и заказы не затрагиваются."""
from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Index, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from src.app.database.session import Base


class Visit(Base):
    __tablename__ = "store_visits"
    __table_args__ = (Index("ix_store_visits_schedule", "completed_at", "visit_date", "visit_time"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    model: Mapped[str] = mapped_column(String(600))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    trade_in_model: Mapped[str | None] = mapped_column(String(600))
    trade_in_estimate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    visitor: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(15))
    # Местные дата и время магазина (Москва). Можно договориться только о дне.
    visit_date: Mapped[date | None]
    visit_time: Mapped[time | None]
    note: Mapped[str | None] = mapped_column(String(2000))
    version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
