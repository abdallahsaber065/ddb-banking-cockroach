"""REST API for the banking transfer demo."""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal

from fastapi import FastAPI, HTTPException, Response, status
from fastapi.responses import JSONResponse
import psycopg
from psycopg_pool import ConnectionPool

from . import db
from .models import (
    AccountCreate,
    AccountOut,
    HealthOut,
    StatsOut,
    TransferCreate,
    TransferOut,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = db.open_pool()
    yield


app = FastAPI(
    title="Distributed banking transfers",
    description="A small banking API on a three-node CockroachDB cluster.",
    version="0.1.0",
    lifespan=lifespan,
)


def pool() -> ConnectionPool:
    return app.state.pool


@app.exception_handler(db.InsufficientFunds)
async def insufficient_funds_handler(_request, exc: db.InsufficientFunds):
    return JSONResponse(status_code=409, content={"detail": "insufficient funds"})


@app.exception_handler(db.AccountNotFound)
async def account_not_found_handler(_request, exc: db.AccountNotFound):
    return JSONResponse(status_code=404, content={"detail": "account not found"})


@app.exception_handler(psycopg.OperationalError)
async def database_unavailable_handler(_request, exc: psycopg.OperationalError):
    return JSONResponse(status_code=503, content={"detail": "database unavailable, retry"})


@app.exception_handler(db.IdempotencyConflict)
async def idempotency_conflict_handler(_request, exc: db.IdempotencyConflict):
    return JSONResponse(
        status_code=409,
        content={"detail": "idempotency key already used with different parameters"},
    )


@app.get("/health", response_model=HealthOut)
def health():
    try:
        live, total = db.live_nodes(pool())
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "live_nodes": 0, "total_nodes": 0})
    return {"ok": live > 0, "live_nodes": live, "total_nodes": total}


@app.post("/accounts", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
def create_account(payload: AccountCreate):
    row = db.create_account(pool(), payload.owner, payload.initial_balance)
    return row


@app.get("/accounts", response_model=list[AccountOut])
def list_accounts(limit: int = 50):
    return db.list_accounts(pool(), min(limit, 200))


@app.get("/accounts/{account_id}", response_model=AccountOut)
def get_account(account_id: str):
    row = db.get_account(pool(), account_id)
    if row is None:
        raise HTTPException(status_code=404, detail="account not found")
    return row


@app.post("/transfers", response_model=TransferOut)
def create_transfer(payload: TransferCreate, response: Response):
    row = db.transfer(
        pool(),
        str(payload.from_account),
        str(payload.to_account),
        payload.amount,
        payload.idempotency_key,
    )
    response.status_code = status.HTTP_200_OK if row["duplicate"] else status.HTTP_201_CREATED
    return row


@app.get("/transfers/{transfer_id}", response_model=TransferOut)
def get_transfer(transfer_id: str):
    with pool().connection() as conn:
        row = db.get_transfer_by_id(conn, transfer_id)
    if row is None:
        raise HTTPException(status_code=404, detail="transfer not found")
    return row


@app.get("/stats", response_model=StatsOut)
def stats():
    live, total = db.live_nodes(pool())
    sums = db.totals(pool())
    with db._locks:
        counters = dict(db.COUNTERS)
    return {
        **counters,
        **sums,
        "live_nodes": live,
        "total_nodes": total,
    }


@app.post("/admin/reset-counters", status_code=204)
def reset_counters():
    db.reset_counters()
    return Response(status_code=204)


