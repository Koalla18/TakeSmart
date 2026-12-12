import re
from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class VisitInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    model: str = Field(min_length=1, max_length=600)
    price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    trade_in_model: str | None = Field(None, min_length=1, max_length=600)
    trade_in_estimate: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    visitor: str | None = Field(None, max_length=120)
    phone: str
    visit_date: date | None = None
    visit_time: time | None = None
    note: str | None = Field(None, max_length=2000)

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str) -> str:
        digits = re.sub(r"[\s()\-]", "", value)
        if not re.fullmatch(r"[0-9]{4}|\+?[0-9]{10,15}", digits):
            raise ValueError("Введите полный номер или последние 4 цифры")
        return digits.lstrip("+")

    @model_validator(mode="after")
    def check_visit(self):
        if self.trade_in_estimate is not None and not self.trade_in_model:
            raise ValueError("Укажите модель устройства для трейд-ина")
        if self.visit_time is not None:
            if not self.visit_date:
                raise ValueError("Выберите дату визита")
            if self.visit_time.tzinfo or self.visit_time.second or self.visit_time.microsecond:
                raise ValueError("Укажите часы и минуты по Москве")
        return self


class VisitEdit(VisitInput):
    version: int = Field(ge=1)


class VisitStatus(BaseModel):
    version: int = Field(ge=1)
    completed: bool


class VisitOut(VisitEdit):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime
    completed_at: datetime | None


class VisitSearch(BaseModel):
    query: str = Field("", max_length=120)
    completed: bool = False
    visit_date: date | None = None
    calendar_month: date | None = None
    offset: int = Field(0, ge=0)
    limit: int = Field(30, ge=1, le=100)


class VisitPage(BaseModel):
    items: list[VisitOut]
    active: int
    completed: int
    days: list[date] = Field(default_factory=list)


class Suggestion(BaseModel):
    name: str
    price: Decimal | None = None
    min_price: Decimal | None = None
    max_price: Decimal | None = None
