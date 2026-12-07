"""Integration tests against the running cluster. Skipped when the DB is absent."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from app import db


def _pool_or_skip():
    try:
        pool = db.open_pool()
        with pool.connection() as conn:
            conn.execute("SELECT 1")
        return pool
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"database not reachable: {exc}")


@pytest.fixture(scope="module")
def pool():
    p = _pool_or_skip()
    yield p
    p.close()


@pytest.fixture()
def accounts(pool):
    suffix = uuid.uuid4().hex[:8]
    a = db.create_account(pool, f"test-a-{suffix}", Decimal("100.00"))
    b = db.create_account(pool, f"test-b-{suffix}", Decimal("50.00"))
    return a, b


def test_transfer_moves_exact_amount(pool, accounts):
    a, b = accounts
    result = db.transfer(pool, str(a["id"]), str(b["id"]), Decimal("30.00"), f"t-{uuid.uuid4().hex}")

    assert result["duplicate"] is False
    assert result["amount"] == Decimal("30.00")
    assert db.get_account(pool, str(a["id"]))["balance"] == Decimal("70.00")
    assert db.get_account(pool, str(b["id"]))["balance"] == Decimal("80.00")


def test_duplicate_key_moves_money_once(pool, accounts):
    a, b = accounts
    key = f"dup-{uuid.uuid4().hex}"

    first = db.transfer(pool, str(a["id"]), str(b["id"]), Decimal("10.00"), key)
    second = db.transfer(pool, str(a["id"]), str(b["id"]), Decimal("10.00"), key)

    assert second["duplicate"] is True
    assert second["id"] == first["id"]
    assert db.get_account(pool, str(a["id"]))["balance"] == Decimal("90.00")


def test_same_key_different_amount_is_rejected(pool, accounts):
    a, b = accounts
    key = f"conflict-{uuid.uuid4().hex}"
    db.transfer(pool, str(a["id"]), str(b["id"]), Decimal("10.00"), key)

    with pytest.raises(db.IdempotencyConflict):
        db.transfer(pool, str(a["id"]), str(b["id"]), Decimal("11.00"), key)


def test_insufficient_funds_leaves_balance(pool, accounts):
    a, b = accounts
    with pytest.raises(db.InsufficientFunds):
        db.transfer(pool, str(a["id"]), str(b["id"]), Decimal("150.00"), f"ins-{uuid.uuid4().hex}")

    assert db.get_account(pool, str(a["id"]))["balance"] == Decimal("100.00")


def test_concurrent_transfers_conserve_money(pool, accounts):
    a, b = accounts
    start_total = Decimal("150.00")

    def send(i: int):
        return db.transfer(
            pool, str(a["id"]), str(b["id"]), Decimal("1.00"), f"conc-{uuid.uuid4().hex}-{i}"
        )

    with ThreadPoolExecutor(max_workers=5) as pool_exec:
        results = list(pool_exec.map(send, range(20)))

    assert all(not r["duplicate"] for r in results)
    end_a = db.get_account(pool, str(a["id"]))["balance"]
    end_b = db.get_account(pool, str(b["id"]))["balance"]
    assert end_a + end_b == start_total
    assert end_a == Decimal("80.00")


def test_ledger_is_double_entry(pool, accounts):
    a, b = accounts
    result = db.transfer(pool, str(a["id"]), str(b["id"]), Decimal("5.00"), f"led-{uuid.uuid4().hex}")
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT direction, amount FROM ledger_entries WHERE transfer_id = %s ORDER BY direction",
            (result["id"],),
        ).fetchall()
    assert len(rows) == 2
    assert {r[0] for r in rows} == {"debit", "credit"}
    assert sum(r[1] for r in rows) == Decimal("10.00")

