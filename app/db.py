"""Database access, retry loop and the transfer transaction."""

from __future__ import annotations

import itertools
import logging
import os
import random
import sys
import threading
import time
from contextlib import contextmanager
from decimal import Decimal
from typing import Callable, TypeVar

import psycopg
from psycopg_pool import ConnectionPool

log = logging.getLogger("bank.db")

DSN = os.environ.get(
    "DATABASE_URL",
    "postgresql://root@localhost:26257/bank?sslmode=disable",
)
DSNS = [
    dsn.strip()
    for dsn in os.environ.get(
        "DATABASE_URLS",
        "postgresql://root@roach1:26257/bank?sslmode=disable,"
        "postgresql://root@roach2:26257/bank?sslmode=disable,"
        "postgresql://root@roach3:26257/bank?sslmode=disable",
    ).split(",")
    if dsn.strip()
]

RETRYABLE_SQLSTATES = {"40001", "40P01"}  # serialization failure, deadlock
COUNTERS = {"requests": 0, "transfers": 0, "retries": 0, "duplicates": 0}
_locks = threading.Lock()
T = TypeVar("T")


class BankError(Exception):
    """Base class for errors the API maps to HTTP responses."""


class AccountNotFound(BankError):
    pass


class InsufficientFunds(BankError):
    pass


class IdempotencyConflict(BankError):
    pass


class PoolRouter:
    """One pool per database node, chosen round-robin.

    HAProxy is the external SQL entry point, but inside the app a per-node pool
    keeps every node busy and makes a dead node visible to the retry loop.
    """

    def __init__(self, dsns: list[str]):
        self.pools = [
            ConnectionPool(
                conninfo=dsn,
                min_size=2,
                max_size=8,
                timeout=10,
                kwargs={"autocommit": False},
                open=True,
                name=f"bank-pool-{i}",
            )
            for i, dsn in enumerate(dsns)
        ]
        self._cycle = itertools.cycle(range(len(self.pools)))
        self._cooling: dict[int, float] = {}
        for pool in self.pools:
            pool.wait(timeout=15)

    def _next_index(self) -> int:
        for _ in range(len(self.pools)):
            index = next(self._cycle)
            if time.monotonic() >= self._cooling.get(index, 0):
                return index
        raise psycopg.OperationalError("all database nodes are cooling down")

    @contextmanager
    def connection(self):
        last: BaseException | None = None
        for _ in range(len(self.pools)):
            index = self._next_index()
            manager = self.pools[index].connection()
            try:
                conn = manager.__enter__()
            except psycopg.OperationalError as exc:
                self._cooling[index] = time.monotonic() + 5
                last = exc
                continue
            try:
                yield conn
            except BaseException:
                manager.__exit__(*sys.exc_info())
                raise
            else:
                manager.__exit__(None, None, None)
                return
        raise last or psycopg.OperationalError("no database node available")

    def close(self) -> None:
        for pool in self.pools:
            pool.close()


def open_pool() -> PoolRouter:
    return PoolRouter(DSNS)


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, psycopg.OperationalError):
        return True
    if isinstance(exc, psycopg.Error):
        return exc.sqlstate in RETRYABLE_SQLSTATES
    return False


def retry_transaction(
    pool: ConnectionPool,
    work: Callable[[psycopg.Connection], T],
    *,
    attempts: int = 10,
    base_delay: float = 0.05,
    max_delay: float = 2.0,
    sleeper: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
) -> T:
    """Run work inside a transaction, retrying serialization failures.

    CockroachDB returns SQLSTATE 40001 when a transaction conflicts with a
    concurrent one. The whole transaction has to be replayed; retrying a single
    statement is not enough. 40P01 (deadlock) is retried the same way.
    """
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            with pool.connection() as conn:
                with conn.transaction():
                    return work(conn)
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            last = exc
            if not _retryable(exc) or attempt == attempts:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            delay *= 0.5 + rng()
            with _locks:
                COUNTERS["retries"] += 1
            log.warning(
                "retrying transaction after %s (%s), attempt %d, sleep %.3fs",
                type(exc).__name__,
                getattr(exc, "sqlstate", None),
                attempt,
                delay,
            )
            sleeper(delay)
    raise RuntimeError("unreachable") from last


def _row_to_dict(row, columns) -> dict:
    return dict(zip(columns, row))


TRANSFER_COLUMNS = (
    "id", "idempotency_key", "from_account", "to_account",
    "amount", "status", "created_at",
)


def get_transfer_by_key(conn: psycopg.Connection, key: str) -> dict | None:
    row = conn.execute(
        "SELECT id, idempotency_key, from_account, to_account, amount, status, created_at "
        "FROM transfers WHERE idempotency_key = %s",
        (key,),
    ).fetchone()
    return _row_to_dict(row, TRANSFER_COLUMNS) if row else None


def get_transfer_by_id(conn: psycopg.Connection, transfer_id: str) -> dict | None:
    row = conn.execute(
        "SELECT id, idempotency_key, from_account, to_account, amount, status, created_at "
        "FROM transfers WHERE id = %s",
        (transfer_id,),
    ).fetchone()
    return _row_to_dict(row, TRANSFER_COLUMNS) if row else None


def transfer(
    pool: ConnectionPool,
    from_account: str,
    to_account: str,
    amount: Decimal,
    idempotency_key: str,
) -> dict:
    """Move money in one serializable transaction.

    Returns the transfer row plus `duplicate` and `attempts`. A repeated key
    returns the stored row and does not move money again.
    """
    amount = amount.quantize(Decimal("0.01"))
    if amount <= 0:
        raise ValueError("amount must be positive")
    with _locks:
        COUNTERS["requests"] += 1

    def work(conn: psycopg.Connection) -> dict:
        inserted = conn.execute(
            "INSERT INTO transfers (idempotency_key, from_account, to_account, amount) "
            "VALUES (%s, %s, %s, %s) "
            "RETURNING id, idempotency_key, from_account, to_account, amount, status, created_at",
            (idempotency_key, from_account, to_account, amount),
        ).fetchone()
        locked = conn.execute(
            "SELECT id, balance FROM accounts WHERE id IN (%s, %s) "
            "ORDER BY id FOR UPDATE",
            (from_account, to_account),
        ).fetchall()
        balances = {str(row[0]): row[1] for row in locked}
        if from_account not in balances:
            raise AccountNotFound(from_account)
        if to_account not in balances:
            raise AccountNotFound(to_account)
        if balances[from_account] < amount:
            raise InsufficientFunds(from_account)
        conn.execute(
            "UPDATE accounts SET balance = balance - %s WHERE id = %s",
            (amount, from_account),
        )
        conn.execute(
            "UPDATE accounts SET balance = balance + %s WHERE id = %s",
            (amount, to_account),
        )
        conn.execute(
            "INSERT INTO ledger_entries (transfer_id, account_id, direction, amount) "
            "VALUES (%s, %s, 'debit', %s), (%s, %s, 'credit', %s)",
            (inserted[0], from_account, amount, inserted[0], to_account, amount),
        )
        result = _row_to_dict(inserted, TRANSFER_COLUMNS)
        result["duplicate"] = False
        return result

    try:
        result = retry_transaction(pool, work)
        with _locks:
            COUNTERS["transfers"] += 1
        return result
    except psycopg.errors.UniqueViolation:
        with pool.connection() as conn:
            existing = get_transfer_by_key(conn, idempotency_key)
        if existing is None:
            raise
        same = (
            str(existing["from_account"]) == str(from_account)
            and str(existing["to_account"]) == str(to_account)
            and existing["amount"] == amount
        )
        if not same:
            raise IdempotencyConflict(idempotency_key) from None
        existing["duplicate"] = True
        with _locks:
            COUNTERS["duplicates"] += 1
        return existing
    except psycopg.errors.ForeignKeyViolation as exc:
        raise AccountNotFound(str(exc)) from exc


def list_accounts(pool: ConnectionPool, limit: int = 50) -> list[dict]:
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT id, owner, balance, created_at FROM accounts ORDER BY owner LIMIT %s",
            (limit,),
        ).fetchall()
    return [
        {"id": r[0], "owner": r[1], "balance": r[2], "created_at": r[3]}
        for r in rows
    ]


def get_account(pool: ConnectionPool, account_id: str) -> dict | None:
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT id, owner, balance, created_at FROM accounts WHERE id = %s",
            (account_id,),
        ).fetchone()
    if row is None:
        return None
    return {"id": row[0], "owner": row[1], "balance": row[2], "created_at": row[3]}


def create_account(pool: ConnectionPool, owner: str, balance: Decimal) -> dict:
    with pool.connection() as conn:
        row = conn.execute(
            "INSERT INTO accounts (owner, balance) VALUES (%s, %s) "
            "RETURNING id, owner, balance, created_at",
            (owner, balance),
        ).fetchone()
    return {"id": row[0], "owner": row[1], "balance": row[2], "created_at": row[3]}


def live_nodes(pool: ConnectionPool) -> tuple[int, int]:
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT count(*) FILTER (WHERE is_live), count(*) FROM crdb_internal.gossip_nodes"
        ).fetchone()
    return int(row[0]), int(row[1])


def totals(pool: ConnectionPool) -> dict:
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT count(*), coalesce(sum(amount), 0) FROM transfers WHERE status = 'completed'"
        ).fetchone()
        accounts = conn.execute("SELECT count(*) FROM accounts").fetchone()[0]
    return {"transfers": int(row[0]), "moved": row[1], "accounts": int(accounts)}


def reset_counters() -> None:
    with _locks:
        for key in COUNTERS:
            COUNTERS[key] = 0










