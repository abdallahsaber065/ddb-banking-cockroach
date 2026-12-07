"""Unit tests for the retry loop. No database needed."""

from __future__ import annotations

from contextlib import contextmanager

import psycopg
import pytest

from app.db import retry_transaction


class FakeConnection:
    @contextmanager
    def transaction(self):
        yield self


class FakePool:
    def __init__(self):
        self.calls = 0

    @contextmanager
    def connection(self):
        self.calls += 1
        yield FakeConnection()


def test_retries_serialization_failure_then_succeeds():
    pool = FakePool()
    sleeps: list[float] = []
    attempts = {"n": 0}

    def work(_conn):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise psycopg.errors.SerializationFailure("restart transaction")
        return "ok"

    result = retry_transaction(
        pool, work, attempts=5, sleeper=sleeps.append, rng=lambda: 0.0
    )

    assert result == "ok"
    assert attempts["n"] == 3
    assert len(sleeps) == 2
    assert sleeps[0] < sleeps[1]


def test_gives_up_after_max_attempts():
    pool = FakePool()

    def work(_conn):
        raise psycopg.errors.SerializationFailure("still conflicting")

    with pytest.raises(psycopg.errors.SerializationFailure):
        retry_transaction(pool, work, attempts=4, sleeper=lambda _s: None)
    assert pool.calls == 4


def test_does_not_retry_unique_violation():
    pool = FakePool()
    calls = {"n": 0}

    def work(_conn):
        calls["n"] += 1
        raise psycopg.errors.UniqueViolation("duplicate key")

    with pytest.raises(psycopg.errors.UniqueViolation):
        retry_transaction(pool, work, attempts=5, sleeper=lambda _s: None)
    assert calls["n"] == 1
    assert pool.calls == 1
