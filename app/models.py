"""Request and response models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class AccountCreate(BaseModel):
    owner: str = Field(min_length=1, max_length=80)
    initial_balance: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=14, decimal_places=2)


class AccountOut(BaseModel):
    id: UUID
    owner: str
    balance: Decimal
    created_at: datetime


class TransferCreate(BaseModel):
    from_account: UUID
    to_account: UUID
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    idempotency_key: str = Field(min_length=8, max_length=80)


class TransferOut(BaseModel):
    id: UUID
    idempotency_key: str
    from_account: UUID
    to_account: UUID
    amount: Decimal
    status: str
    created_at: datetime
    duplicate: bool = False


class HealthOut(BaseModel):
    ok: bool
    live_nodes: int
    total_nodes: int


class StatsOut(BaseModel):
    requests: int
    transfers: int
    retries: int
    duplicates: int
    accounts: int
    moved: Decimal
    live_nodes: int
    total_nodes: int
