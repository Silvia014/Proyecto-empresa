"""Structured, dual-currency terms shared by drafting and approval."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Price(BaseModel):
    basis: Literal["event", "cover"]
    usd: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    cop: Decimal = Field(gt=0, max_digits=16, decimal_places=2)


class Terms(BaseModel):
    setup_business_days: int | None = Field(default=None, ge=0, le=3650)
    unit_price: Price | None = None
    annual_usd: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    annual_cop: Decimal | None = Field(default=None, gt=0, max_digits=16, decimal_places=2)

    @model_validator(mode="after")
    def annual_pair(self):
        if (self.annual_usd is None) != (self.annual_cop is None):
            raise ValueError("Confirm the annual estimate in both USD and COP.")
        return self
