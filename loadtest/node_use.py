"""Per-node counters that only ever go up, so before/after deltas are valid.

Run inside the compose network:
    docker compose exec api python loadtest/node_use.py --out results/node_use_before.json
"""

from __future__ import annotations

import argparse
import json
import pathlib
from datetime import datetime, timezone

import psycopg

HOSTS = ["roach1", "roach2", "roach3"]
NAMES = (
    "sql.query.count",
    "sql.select.count",
    "sql.insert.count",
    "sql.update.count",
    "sql.txn.begin.count",
    "sql.txn.commit.count",
    "sql.failure.count",
)
QUERY = "select name, value from crdb_internal.node_metrics where name = any(%s)"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    nodes = []
    for host in HOSTS:
        dsn = f"postgresql://root@{host}:26257/bank?sslmode=disable"
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            rows = conn.execute(QUERY, (list(NAMES),)).fetchall()
        metrics = {name: float(value) for name, value in rows}
        nodes.append({"host": host, "metrics": metrics})

    total = sum(n["metrics"].get("sql.query.count", 0) for n in nodes) or 1
    for node in nodes:
        node["share_percent"] = round(
            100 * node["metrics"].get("sql.query.count", 0) / total, 2
        )

    payload = {"captured_at": datetime.now(timezone.utc).isoformat(), "nodes": nodes}
    out = pathlib.Path(args.out) if args.out else pathlib.Path(__file__).parent / "results" / "node_use.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    for node in nodes:
        m = node["metrics"]
        print(
            f"{node['host']}: queries {int(m.get('sql.query.count', 0))} "
            f"({node['share_percent']}%), selects {int(m.get('sql.select.count', 0))}, "
            f"inserts {int(m.get('sql.insert.count', 0))}, updates {int(m.get('sql.update.count', 0))}, "
            f"commits {int(m.get('sql.txn.commit.count', 0))}, failures {int(m.get('sql.failure.count', 0))}"
        )
    print("written", out)


if __name__ == "__main__":
    main()
