# Distributed banking transfers on CockroachDB

Final project for Distributed Database Systems (02-24-01415), Fall 2026.

A small banking API on a three-node CockroachDB v23.1 cluster. It shows serialization retries,
idempotent transfers, node failover and per-node load, with the evidence in `report/`.

## Stack

- CockroachDB v23.1.30, three nodes, one Docker volume each.
- Python 3.12, FastAPI, psycopg 3 with a pool per node.
- HAProxy 3.4 publishes the SQL port for external tools and the DB console probes.
- Docker Compose for the whole stack.

## Run

```powershell
docker compose up -d
docker compose cp db/init.sql roach1:/tmp/init.sql
docker compose exec roach1 cockroach sql --insecure --host=roach1 --file=/tmp/init.sql
```

The API listens on port 8000 inside the compose network and is published on
`127.0.0.1:8088`. Commands below run inside the API container so they work regardless of the
host's port forwarding.

```powershell
docker compose exec api curl -s localhost:8000/health
```

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | live and total node count |
| POST | `/accounts` | create an account with an opening balance |
| GET | `/accounts` | list accounts |
| GET | `/accounts/{id}` | one account |
| POST | `/transfers` | move money, requires `idempotency_key` |
| GET | `/transfers/{id}` | one transfer |
| GET | `/stats` | counters, totals, live nodes |

A transfer body:

```json
{
  "from_account": "uuid",
  "to_account": "uuid",
  "amount": "25.00",
  "idempotency_key": "client-generated-unique-string"
}
```

The first accepted request returns 201. A replay with the same key returns 200 and
`"duplicate": true`. Same key with different parameters returns 409.

## Tests

```powershell
docker compose exec api python -m pytest -q
```

Nine tests: three unit tests for the retry loop and six integration tests against the cluster
(exact amount, duplicate key, conflicting key, insufficient funds, concurrent transfers, double
entry ledger).

## Load test

```powershell
docker compose exec api python loadtest/run.py --clients 30 --transfers 1000 --accounts 60
```

The script writes `loadtest/results/load_<id>.json` with throughput, latency percentiles, status
counts, retry delta and a balance conservation check. Per-node counters:

```powershell
docker compose exec api python loadtest/node_use.py --out loadtest/results/node_use_before.json
# run the load test
docker compose exec api python loadtest/node_use.py --out loadtest/results/node_use_after.json
```

## Failover

```powershell
./scripts/failover.ps1
```

The script starts a 60 second load, stops `roach2` after 10 seconds, starts it again 12 seconds
later, and prints the load result. The API keeps answering with two live nodes during the outage.

## Results at a glance

| Run | Result |
| --- | --- |
| 1,000 transfers, 30 clients | 100% success, 11.5 transfers/s, p50 1.68 s, p95 7.24 s, 395 retries |
| Balance conservation | sum of balances identical before and after |
| Per-node share | 33.8%, 33.7%, 32.5% of statements |
| Failover, roach2 down 12 s | 474 transfers, 0 failed, 94 retries, cluster back to 3 nodes |

The full report is `report/Project Report + DDB Banking.pdf`.

## Layout

```
app/            FastAPI service, retry loop, pool router, transfer transaction
db/init.sql     schema and seed accounts
tests/          unit and integration tests
loadtest/       load client and per-node metrics
scripts/        failover orchestration
docs/           ERD and architecture diagrams (Graphviz source and PNG)
report/         report source, figures and the built PDF
```

## Limits

The cluster runs on one machine through Docker Desktop, so all nodes share one CPU and disk. The
cluster is insecure and the API has no authentication. The failover test stops and restarts a
node; it does not simulate a network partition with a minority of nodes.
