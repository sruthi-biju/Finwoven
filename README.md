# Finwoven

Finwoven implements the **Financial Relationship Intelligence Platform** handbook (`SOLUTION_HANDBOOK.md` v0.2.2):
a living bitemporal knowledge graph over banking data for Customer 360, cross-sell, churn indicators, needs analysis
and (later) responsible wealth planning.

> **Synthetic data only.** This repository must never contain or load real customer data, employer data or secrets.
> `FINWOVEN_DATA_MODE=synthetic` is enforced by the API, the worker and the simulator. Nothing here is financial advice.

> **Status:** Phase 0 (local scaffold). See `PROJECT_STATUS.md` for what is planned, implemented and verified.
> Not production-ready: see `REQUIREMENTS_AND_GATES.md`.

## How it runs (local-first, ADR-014)

Everything runs natively on your device. There is no Docker, Compose, WSL requirement, Kubernetes or cloud.

| Part | Runs as | Bound to |
|---|---|---|
| PostgreSQL 18.7 (canonical store, outbox) | Windows service / systemd | 127.0.0.1:5432 |
| Neo4j Community 2026.10.2 (graph projection, Java 21) | Windows service / systemd | 127.0.0.1:7474, 7687 |
| FastAPI API (Python 3.14 via uv) | native process | 127.0.0.1:8000 |
| Worker (outbox -> Neo4j) | native process | — |
| Web app (React, Vite, Node 26) | Vite dev server, or built and served by FastAPI in demo mode | 127.0.0.1:5173 / :8000 |

## Quick start (Windows, PowerShell)

Use PowerShell (not Command Prompt) and keep the repository outside OneDrive. Commands are listed in the order you run them. Steps 1–3 once per device. See `docs/runbooks/local-setup.md` for detail.

```powershell
# 0. Get the code outside OneDrive (needs Git: winget install --exact --id Git.Git)
New-Item -ItemType Directory -Force C:\dev | Out-Null; cd C:\dev
git clone https://github.com/sruthi-biju/Finwoven.git
cd Finwoven

# 1. Allow local scripts for your user (once)
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

# 2. Install tools and services (run PowerShell as Administrator, once per device)
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install.ps1

# 3. In a new, normal PowerShell window, from the repo folder
uv sync --locked --project backend
.\scripts\windows\start-services.ps1
uv run --project backend python scripts\dev.py doctor --require-services
uv run --project backend python scripts\dev.py init-db
uv run --project backend python scripts\dev.py migrate
uv run --project backend python scripts\dev.py migrate --database finwoven_test --skip-neo4j
uv run --project backend python scripts\dev.py seed-users
uv run --project backend python scripts\dev.py seed          # 1,000 synthetic customers; --scale tiny for 24
uv run --project backend python scripts\dev.py reconcile     # source reconciliation report

# 4. Demo (builds the web app and serves it from FastAPI) -> open http://127.0.0.1:8000
uv run --project backend python scripts\dev.py demo

# 5. Full check
uv run --project backend python scripts\dev.py verify

# 6. Stop the database services when you are done
.\scripts\windows\stop-services.ps1
```

Ubuntu 24.04 uses `scripts/linux/*.sh` with the same `dev.py` commands.

## Repository layout

```
apps/web/                 React + TypeScript + Tailwind + shadcn/ui
backend/app/              FastAPI modular monolith (core packages + empty wealth packages)
backend/worker/           outbox -> Neo4j projection worker
migrations/postgres/      Alembic (RLS on institution_id)
migrations/neo4j/         versioned Cypher (constraints)
simulator/finwoven_sim/   seeded synthetic data generator
tests/                    unit, integration, security, contract (+ e2e in apps/web)
infra/local/              native PostgreSQL / Neo4j config templates
scripts/dev.py            one cross-platform entry point (stdlib only)
scripts/windows|linux/    install / start / stop / status for the two services
docs/                     ADRs, API, ontology, runbooks
```

## Licence

Not yet decided (open decision D17). Until then: all rights reserved.
