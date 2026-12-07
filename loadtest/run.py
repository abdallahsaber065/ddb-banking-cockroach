"""Concurrent transfer load test.

Runs inside the compose network, for example:
    docker compose exec api python loadtest/run.py --clients 40 --transfers 2000
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import random
import statistics
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal

import httpx

RESULTS = pathlib.Path(__file__).parent / "results"


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


async def create_accounts(client: httpx.AsyncClient, count: int, tag: str) -> list[dict]:
    accounts = []
    for i in range(count):
        response = await client.post(
            "/accounts", json={"owner": f"load-{tag}-{i}", "initial_balance": "100000.00"}
        )
        response.raise_for_status()
        accounts.append(response.json())
    return accounts


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--clients", type=int, default=40)
    parser.add_argument("--transfers", type=int, default=2000)
    parser.add_argument("--duration", type=float, default=0)
    parser.add_argument("--accounts", type=int, default=30)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    run_id = uuid.uuid4().hex[:8]
    limits = httpx.Limits(max_connections=args.clients, max_keepalive_connections=args.clients)
    timeout = httpx.Timeout(30.0)
    async with httpx.AsyncClient(base_url=args.base_url, timeout=timeout, limits=limits) as client:
        health = (await client.get("/health")).json()
        print("health before load:", health)
        accounts = await create_accounts(client, args.accounts, run_id)
        before_sum = sum(Decimal(a["balance"]) for a in accounts)
        stats_before = (await client.get("/stats")).json()

        latencies: list[float] = []
        statuses: Counter[int] = Counter()
        errors: list[str] = []
        started = time.perf_counter()
        deadline = started + args.duration if args.duration else None
        counter = {"n": 0}
        lock = asyncio.Lock()
        semaphore = asyncio.Semaphore(args.clients)
        ids = [a["id"] for a in accounts]
        n_accounts = len(ids)

        async def worker() -> None:
            while True:
                async with semaphore:
                    async with lock:
                        if deadline is not None and time.perf_counter() >= deadline:
                            return
                        if args.transfers and counter["n"] >= args.transfers:
                            return
                        counter["n"] += 1
                        index = counter["n"]
                    source, target = random.sample(ids, 2)
                    amount = f"{random.randint(1, 5)}.00"
                    key = f"load-{run_id}-{index}"
                    t0 = time.perf_counter()
                    try:
                        response = await client.post(
                            "/transfers",
                            json={
                                "from_account": source,
                                "to_account": target,
                                "amount": amount,
                                "idempotency_key": key,
                            },
                        )
                        latency = time.perf_counter() - t0
                        latencies.append(latency)
                        statuses[response.status_code] += 1
                    except Exception as exc:  # noqa: BLE001 - reported in the summary
                        latency = time.perf_counter() - t0
                        latencies.append(latency)
                        statuses["exception"] += 1
                        if len(errors) < 5:
                            errors.append(f"{type(exc).__name__}: {exc}")

        tasks = [asyncio.create_task(worker()) for _ in range(args.clients)]
        await asyncio.gather(*tasks)
        elapsed = time.perf_counter() - started

        stats_after = (await client.get("/stats")).json()
        final_balances = []
        for account in accounts:
            response = await client.get(f"/accounts/{account['id']}")
            response.raise_for_status()
            final_balances.append(Decimal(response.json()["balance"]))
        after_sum = sum(final_balances)

    ok = statuses[200] + statuses[201]
    summary = {
        "run_id": run_id,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "clients": args.clients,
            "transfers": args.transfers,
            "duration": args.duration,
            "accounts": args.accounts,
        },
        "elapsed_seconds": round(elapsed, 2),
        "requests": sum(statuses.values()),
        "ok": ok,
        "error_rate": round(1 - ok / max(1, sum(statuses.values())), 4),
        "status_counts": dict(statuses),
        "throughput_rps": round(sum(statuses.values()) / elapsed, 1) if elapsed else 0,
        "latency_ms": {
            "mean": round(statistics.mean(latencies) * 1000, 2) if latencies else 0,
            "p50": round(percentile(latencies, 0.50) * 1000, 2),
            "p95": round(percentile(latencies, 0.95) * 1000, 2),
            "p99": round(percentile(latencies, 0.99) * 1000, 2),
        },
        "stats_before": stats_before,
        "stats_after": stats_after,
        "retries_during_run": stats_after["retries"] - stats_before["retries"],
        "transfers_during_run": stats_after["transfers"] - stats_before["transfers"],
        "balances_preserved": before_sum == after_sum,
        "sample_errors": errors,
    }

    RESULTS.mkdir(parents=True, exist_ok=True)
    out = pathlib.Path(args.out) if args.out else RESULTS / f"load_{run_id}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("stats_before", "stats_after")}, indent=2))
    print("written", out)


if __name__ == "__main__":
    asyncio.run(main())

