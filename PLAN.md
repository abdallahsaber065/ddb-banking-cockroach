# Plan: distributed banking transfers on CockroachDB

Course: Distributed Database Systems (02-24-01415), Fall 2026.
Deadline: 21 December 2026. Team size 4-6; this repository is prepared by Abdallah Saber (23012064).

## Goal

Build a small banking transfer service on a three-node CockroachDB v23.1 cluster and show, with
evidence, that it survives the failures the brief lists:

- serialization failures are retried,
- a repeated transfer request is applied once (idempotency key),
- the application keeps serving when one database node is stopped,
- concurrent inserts are handled under load,
- all three nodes do real work.

## Architecture

```
client -> FastAPI (host or container) -> HAProxy :26257 -> 3x cockroach v23.1
                                                          (26257, 26258, 26259)
```

- HAProxy gives one stable SQL endpoint and active health checks, so the driver does not pin to a
  node that just died.
- The app opens a psycopg3 pool through HAProxy. Each transfer runs in one `SERIALIZABLE`
  transaction: debit, credit, transfer row, two ledger rows.
- Retry wrapper catches SQLSTATE 40001 (serialization) and 40P01 (deadlock), backs off with
  jitter, and re-runs the whole transaction. Connection errors also retry.
- Idempotency: `transfers.idempotency_key` is unique. A duplicate request hits 23505, the service
  returns the stored transfer instead of moving money twice.
- Schema is append-only for money movement: accounts hold the balance, ledger entries hold the
  double-entry history, and transfers hold the request. A check constraint blocks negative
  balances.

## Repo layout

```
docker-compose.yml     3 cockroach nodes + haproxy (v23.1)
haproxy/haproxy.cfg    TCP load balancer, health checks
db/init.sql            database, tables, indexes, seed accounts
app/main.py            FastAPI endpoints
app/db.py              pool, retry wrapper, insert helpers
app/models.py          request/response models
tests/                 unit tests (retry, idempotency logic) and integration tests
loadtest/run.py        concurrent transfers, latency and error report
loadtest/node_use.py   per-node statement counts
scripts/failover.ps1   stop a node during load, verify, restart
docs/erd.mmd           ERD source
docs/figures/          generated charts
report/report.md       report source
report/build.ps1       pandoc + LibreOffice build
```

## Milestones and commits

1. `chore: scaffold repo and plan`
2. `feat(cluster): three-node cockroach v23.1 with haproxy`
3. `feat(db): schema, constraints and seed data`
4. `feat(app): account and transfer endpoints`
5. `feat(app): serialization retry and idempotent transfers`
6. `test: retry wrapper and idempotency behaviour`
7. `feat(load): concurrent load test and node utilisation`
8. `feat(failover): node kill script and recovery check`
9. `docs: ERD, runbook and results`
10. `docs: project report`

## Experiments

- Warm up with 200 transfers, then run 2,000 transfers from 50 concurrent clients and record
  throughput, p50/p95 latency, error rate and retry count.
- Query `crdb_internal.node_statement_statistics` on each node before and after, to show all three
  nodes executed statements.
- Failover run: start the same load, stop `cockroach2`, keep the load running for 30 seconds,
  restart the node, then show zero failed client transfers and a healthy cluster.
- Duplicate run: send the same idempotency key 20 times concurrently; exactly one transfer row,
  one debit and one credit.

## Test plan

- Unit: retry only on 40001/40P01, gives up after N attempts, backs off, does not retry 23505.
- Unit: duplicate key path returns the stored transfer and does not re-apply money.
- Integration (cluster): transfer moves exactly the amount, negative balance rejected, duplicate
  key applied once, concurrent transfers keep the total conserved.
- Failure: kill node, app keeps answering; restart, cluster returns to 3 live nodes.

## Risks

- Docker image must be v23.1, not latest, to match the brief.
- HAProxy must not be a single point of failure for the demo; it runs as its own container and is
  restarted with the stack.
- The report needs screenshots. Figures are generated from the actual runs, and the cluster status
  and node counts are captured as text and images.
