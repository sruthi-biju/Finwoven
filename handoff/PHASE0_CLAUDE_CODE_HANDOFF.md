# Finwoven Phase 0: Claude Code handoff (local-first + review hardening)
Date: 2026-12-08. Status: PLANNED (nothing implemented or verified).
Full plan: "Finwoven Phase 0 Implementation Plan" doc. Standing rules: CLAUDE.md. Slice prompts: BUILD_PROMPTS.md.

## Read first
CLAUDE.md, SOLUTION_HANDBOOK.md v0.2.2 (§3, §12, §13, §15, §15.1 A1, §15.2 A2), REQUIREMENTS_AND_GATES.md, PROJECT_STATUS.md, DECISIONS.md (ADR-009..020), BUILD_PROMPTS.md.

## Target
Native Windows 10/11 (PowerShell) on several devices; CI on ubuntu-24.04 (every push/PR) and windows-2025 (PRs to main). No Docker, Compose, WSL requirement, Kubernetes or cloud. GitHub repo https://github.com/sruthi-biju/Finwoven (exists; nothing pushed yet).

## Goal
Native PostgreSQL 18.7 + Neo4j Community 2026.10.2 as Windows services (Java 21), bound to 127.0.0.1. Backend: uv-managed Python 3.14, one universal uv.lock, async-first FastAPI + one async worker (LISTEN/NOTIFY + poll). Real login (cookie sessions). Postgres RLS on institution_id. API reads Neo4j only; worker writes; Cypher allowlist. Web: Vite + React + Tailwind 4 + shadcn/ui, TanStack Table, react-hook-form + zod, @hey-api/openapi-ts client. Demo mode: FastAPI serves the built web app with strict CSP. `python scripts/dev.py verify` green on Windows and Ubuntu. Running app uses real services only (test doubles only inside tests).

## Pins (official registries, 2026-12-08; not yet tested together)
Runtimes: uv 0.13.13, Python 3.14, Node 26.14.0 LTS, PostgreSQL 18.7, Neo4j 2026.10.2 (fallback 5.26), Java 21.
Python: fastapi 0.165.2, uvicorn 0.56.0, pydantic 2.14.4, pydantic-settings 2.16.4, SQLAlchemy 2.1.10, alembic 1.20.1, psycopg[binary] 3.3.10, neo4j 6.4.1, argon2-cffi 25.1.0, structlog 26.1.0, PyJWT 2.15.1, httpx 0.29.0, numpy 2.5.5, Faker 40.69.0, pytest 9.2.0, pytest-asyncio 1.5.0, pytest-cov 7.1.0, hypothesis 6.170.34, schemathesis 4.35.2, import-linter 2.17, ruff 0.17.6, mypy 2.4.1, pip-audit 2.10.1.
npm: react/react-dom 19.3.1, typescript 6.0.3 (NOT 7.x), typescript-eslint 8.75.0, eslint 10.16.0, vite 8.4.2, @vitejs/plugin-react 6.3.1, tailwindcss + @tailwindcss/vite 4.3.5, shadcn 4.24.1 (CLI), @radix-ui/react-slot 1.5.3, class-variance-authority 0.7.1, tailwind-merge 3.7.3, lucide-react 1.89.0, @tanstack/react-table 9.3.1, react-hook-form 7.93.0, zod 4.6.7, @hookform/resolvers 7.0.12, @hey-api/openapi-ts 0.99.0 (NOT openapi-typescript: needs TS 5), cytoscape 3.35.0, @tanstack/react-query 5.108.7, react-router 8.5.3, vitest 5.1.2, @playwright/test 1.65.2, @axe-core/playwright 4.14.1.
GitHub Actions: pin every action to a full commit SHA.

## Security essentials
Cookie `__Host-finwoven_session` (Secure, HttpOnly, SameSite=Strict, Path=/), server-side sessions (30 min idle, 8 h absolute, rotate at login), CSRF header on unsafe methods + Origin check, Argon2id, login rate limit, audit. HS256 tokens only for tests/machine clients. RLS with FORCE + SET LOCAL finwoven.institution_id per transaction. RFC 9457 problem+json. CSP default-src 'self' (narrow style exception only by ADR if needed).

## Slices
P0-S0..S11 exactly as in BUILD_PROMPTS.md, one commit each, PROJECT_STATUS.md after each.

## Exit
Fresh Windows device: install -> init-secrets -> start-services -> doctor -> init-db -> migrate -> seed-users -> seed -> demo works -> verify green; both CI jobs green on the same commit.

## Still open
CSP style exception (only if needed), code licence, runtime LLM provider/budget, jurisdiction and licences, production deployment target.
