"""Versioned purchase state stored with the last delivered bot response."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.app.core.avito_catalog import ProductQuery


class PriceEvidence(BaseModel):
    variant_key: str = Field(min_length=1, max_length=128)
    revision: int = Field(gt=0)
    amount: int = Field(gt=0)


class PurchasePosition(BaseModel):
    options: list[ProductQuery] = Field(min_length=1, max_length=24)
    price: PriceEvidence | None = None

    @model_validator(mode="after")
    def price_requires_one_variant(self):
        if self.price and len(self.options) != 1:
            raise ValueError("A confirmed price must identify one variant")
        return self


class PickupDraft(BaseModel):
    positions: list[PurchasePosition] = Field(min_length=1, max_length=5)
    stage: Literal["method", "contacts", "price"]
    visit: str = Field(default="", max_length=100)

    @model_validator(mode="after")
    def variants_are_verified(self):
        if any(position.price is None for position in self.positions):
            raise ValueError("Pickup must reference verified variants")
        return self


class PurchaseState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    positions: list[PurchasePosition] = Field(default_factory=list, max_length=12)
    focus: int | None = Field(default=None, ge=0)
    pickup: PickupDraft | None = None

    @model_validator(mode="after")
    def focus_is_valid(self):
        if self.focus is not None and self.focus >= len(self.positions):
            raise ValueError("Purchase focus does not reference a position")
        return self

    @property
    def groups(self) -> list[list[ProductQuery]]:
        return [item.options for item in self.positions]


def stored_purchase(metadata: dict | None) -> PurchaseState | None:
    if metadata and "purchase_state" in metadata:
        return PurchaseState.model_validate(metadata["purchase_state"])
    return None
