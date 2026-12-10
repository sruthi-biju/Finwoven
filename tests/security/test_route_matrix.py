"""Phase 6 S4 (GOV-01, security review): every route in the OpenAPI document, with the wealth
module on, for every kind of caller. Generated from the spec, so a new route is covered
without editing this file.

- Anonymous: every route except login and health answers 401 (never data, never 5xx).
- Browser sessions: unsafe methods without the CSRF token, or from a foreign origin, are refused
  with 403 before anything runs.
- Each role: no route answers 5xx; admin gets no customer or wealth data; adviser writes
  nothing except plan reviews.
- Machine clients (customer:read): no unsafe route except the typed core tools, and no wealth
  data at all.
Synthetic data only."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient

from app.auth import machine_tokens
from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_wealth

pytestmark = pytest.mark.integration
SPEC = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"
PUBLIC = {
    ("POST", "/api/v1/auth/login"),
    ("GET", "/api/v1/health/live"),
    ("GET", "/api/v1/health/ready"),
}
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
# Server-sent events stream: covered by tests/integration/test_actions.py (it never ends).
SKIP = {("GET", "/api/v1/actions/stream"), ("GET", "/api/v1/health/ready")}
# Governance configuration (policies, content, questionnaire) is not customer data.
CUSTOMER_DATA = re.compile(
    r"^/api/v1/(customers|tools|assistant/query|actions|portfolio|evidence|sectors"
    r"|wealth/(?!allocation-policies|policies|education/content|questionnaire))"
)
WEALTH = re.compile(r"^/api/v1/(customers/[^/]+/wealth|wealth|sectors|research|tools/wealth)")


def _routes(spec: dict[str, Any], key: str) -> list[tuple[str, str, str]]:
    """(method, templated path, concrete path) for every operation."""
    out = []
    for path, ops in spec["paths"].items():
        for method in ops:
            if method.upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            concrete = re.sub(r"\{customer_id\}", key, path)
            concrete = re.sub(r"\{sector_key\}", "ai-semis", concrete)
            concrete = re.sub(r"\{[a-z_]+\}", "1", concrete)
            if (method.upper(), path) in SKIP:
                continue
            out.append((method.upper(), path, concrete))
    return sorted(out)


def _graph_down(path: str, r: Any) -> bool:
    """Without Neo4j a graph read answers 503 "graph unavailable" (an honest outage, not a
    crash); CI runs this with Neo4j up, where it must not happen."""
    return "/graph" in path and r.status_code == 503


async def _call(client: AsyncClient, method: str, path: str, headers: dict[str, str]) -> Any:
    if method in UNSAFE:
        return await client.request(method, path, json={}, headers=headers)
    return await client.request(method, path, headers=headers)


async def _login(client: AsyncClient, user: dict[str, object]) -> dict[str, str]:
    client.cookies.clear()
    client.headers["origin"] = "https://testserver"
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return {"x-csrf-token": str(r.json()["csrf_token"])}


@pytest.fixture
def world(
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> dict[str, Any]:
    inst = seed_institution("routes", seed=29)
    ensure_default_wealth(migrator, inst)
    row = migrator.execute(
        "SELECT p.party_key FROM party p JOIN rm_assignment a ON a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_to IS NULL WHERE p.institution_id = %s"
        " ORDER BY p.party_key LIMIT 1",
        (inst,),
    ).fetchone()
    assert row is not None
    key = row[0]
    rm_key, branch = rm_of(inst, key)
    users = {
        "rm": make_user(inst, "rm", rm_key=rm_key),
        "manager": make_user(inst, "manager", branch_code=branch),
        "compliance": make_user(inst, "compliance"),
        "admin": make_user(inst, "admin"),
        "adviser": make_user(inst, "adviser"),
    }
    return {"inst": inst, "key": key, "users": users}


async def test_every_route_for_every_caller(  # noqa: PLR0912 - one matrix
    wealth_client: AsyncClient, settings: Settings, world: dict[str, Any]
) -> None:
    # The committed spec (kept in step with the app by the gen-client drift check in verify).
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    routes = _routes(spec, world["key"])
    assert len(routes) > 80

    # Anonymous.
    wealth_client.cookies.clear()
    failures = []
    for method, path, concrete in routes:
        if (method, path) in PUBLIC:
            continue
        r = await _call(wealth_client, method, concrete, {})
        if r.status_code not in {401, 403}:
            failures.append(("anonymous", method, path, r.status_code))
    # CSRF and origin on every unsafe route.
    csrf = await _login(wealth_client, world["users"]["rm"])
    for method, path, concrete in routes:
        if method not in UNSAFE or (method, path) in PUBLIC:
            continue
        r = await _call(wealth_client, method, concrete, {})
        if r.status_code != 403:
            failures.append(("no-csrf", method, path, r.status_code))
        r = await _call(wealth_client, method, concrete, {**csrf, "origin": "https://evil.example"})
        if r.status_code != 403:
            failures.append(("foreign-origin", method, path, r.status_code))

    # Each role: never 5xx; admin no customer data; adviser writes only reviews.
    for role, user in world["users"].items():
        headers = await _login(wealth_client, user)
        if role == "compliance":
            headers["X-Finwoven-Purpose"] = "audit_review"
        for method, path, concrete in routes:
            if (method, path) == ("POST", "/api/v1/auth/logout"):
                continue
            r = await _call(wealth_client, method, concrete, headers)
            if r.status_code >= 500 and not _graph_down(path, r):
                failures.append((role, method, path, r.status_code))
            if role == "admin" and CUSTOMER_DATA.match(path) and r.status_code < 400:
                failures.append(("admin-data", method, path, r.status_code))
            if (
                role == "adviser"
                and method in UNSAFE
                and r.status_code < 400
                and path != "/api/v1/wealth/plans/{plan_id}/review"
                and not path.startswith("/api/v1/auth/")
            ):
                failures.append(("adviser-write", method, path, r.status_code))

    # Machine client.
    wealth_client.cookies.clear()
    wealth_client.headers.pop("origin", None)
    token = machine_tokens.issue(
        settings,
        institution_id=world["inst"],
        subject="matrix",
        scopes={"customer:read"},
        minutes=5,
    )
    bearer = {"authorization": f"Bearer {token}"}
    for method, path, concrete in routes:
        r = await _call(wealth_client, method, concrete, bearer)
        if r.status_code >= 500 and not _graph_down(path, r):
            failures.append(("machine", method, path, r.status_code))
        if WEALTH.match(path) and r.status_code < 400:
            failures.append(("machine-wealth", method, path, r.status_code))
        tool = path.startswith("/api/v1/tools/") and not path.startswith("/api/v1/tools/wealth")
        if method in UNSAFE and not tool and r.status_code < 400:
            failures.append(("machine-write", method, path, r.status_code))
    assert failures == [], "\n".join(map(str, failures))


async def test_security_headers_on_every_kind_of_response(wealth_client: AsyncClient) -> None:
    """API success, problem and unknown-route responses all carry the hardening headers."""
    for path in ("/api/v1/health/live", "/api/v1/auth/me", "/api/v1/nope"):
        r = await wealth_client.get(path)
        h = r.headers
        assert h.get("x-content-type-options") == "nosniff", path
        assert "frame-ancestors 'none'" in h.get("content-security-policy", ""), path
        assert h.get("referrer-policy"), path
