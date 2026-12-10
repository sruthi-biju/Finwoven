"""Login, sessions, CSRF, rate limiting, audit and machine tokens (ADR-013, GOV-01, GOV-02)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import jwt
import psycopg
import pytest
from httpx import AsyncClient

from app.auth import machine_tokens
from app.auth.sessions import SECURE_COOKIE_NAME, token_hash
from app.core.settings import Settings

pytestmark = [pytest.mark.integration, pytest.mark.security]

LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
LOGOUT = "/api/v1/auth/logout"


async def _login(client: AsyncClient, user: dict[str, object], password: str | None = None):  # type: ignore[no-untyped-def]
    return await client.post(
        LOGIN, json={"username": user["username"], "password": password or user["password"]}
    )


def _audit(
    migrator: psycopg.Connection, institution_id: object, action: str
) -> list[tuple[str, ...]]:
    return migrator.execute(
        "SELECT action, outcome, actor_type, coalesce(actor_id, '') FROM audit_event "
        "WHERE institution_id = %s AND action = %s ORDER BY audit_id",
        (institution_id, action),
    ).fetchall()


async def test_login_success_sets_secure_cookie_and_returns_csrf(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    migrator: psycopg.Connection,
) -> None:
    inst = make_institution("a")
    user = make_user(inst)
    r = await _login(app_client, user)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["username"] == user["username"]
    assert body["user"]["permissions"] == [
        "action:propose",
        "customer:read",
        "insight:review",
        "records:correct",
        "wealth:write",
    ]
    assert len(body["csrf_token"]) == 64
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{SECURE_COOKIE_NAME}=")
    lowered = cookie.lower()
    for attr in ("secure", "httponly", "samesite=strict", "path=/"):
        assert attr in lowered
    assert "domain=" not in lowered
    assert "password" not in r.text.lower()
    assert _audit(migrator, inst, "auth.login") == [
        ("auth.login", "success", "user", str(user["user_id"]))
    ]


async def test_session_stored_as_hash_only(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    migrator: psycopg.Connection,
) -> None:
    inst = make_institution("a")
    user = make_user(inst)
    await _login(app_client, user)
    token = app_client.cookies[SECURE_COOKIE_NAME]
    rows = migrator.execute(
        "SELECT session_hash, idle_expires_at, absolute_expires_at, created_at FROM user_session WHERE user_id = %s",
        (user["user_id"],),
    ).fetchall()
    assert len(rows) == 1
    assert bytes(rows[0][0]) == token_hash(token)
    assert token.encode() not in bytes(rows[0][0])
    assert rows[0][1] - rows[0][3] == timedelta(minutes=30)
    assert rows[0][2] - rows[0][3] == timedelta(hours=8)


@pytest.mark.parametrize("variant", ["wrong_password", "unknown_user", "inactive_user"])
async def test_login_failure_is_generic_and_audited(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    migrator: psycopg.Connection,
    variant: str,
) -> None:
    inst = make_institution("a")
    user = make_user(inst, active=variant != "inactive_user")
    if variant == "unknown_user":
        user = {**user, "username": f"nobody-{uuid.uuid4().hex[:8]}"}
    password = "wrong-password" if variant == "wrong_password" else None
    r = await _login(app_client, user, password)
    assert r.status_code == 401
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["detail"] == "Invalid username or password."
    assert "set-cookie" not in r.headers
    if variant != "unknown_user":
        assert _audit(migrator, inst, "auth.login") == [("auth.login", "failure", "anonymous", "")]


async def test_me_requires_session_and_works_after_login(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    assert (await app_client.get(ME)).status_code == 401
    user = make_user(make_institution("a"))
    login = await _login(app_client, user)
    r = await app_client.get(ME)
    assert r.status_code == 200
    assert r.json()["csrf_token"] == login.json()["csrf_token"]


async def test_garbage_cookie_rejected(app_client: AsyncClient) -> None:
    app_client.cookies.set(SECURE_COOKIE_NAME, "not-a-token")
    assert (await app_client.get(ME)).status_code == 401


async def test_logout_requires_csrf_and_deletes_session(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    migrator: psycopg.Connection,
) -> None:
    inst = make_institution("a")
    user = make_user(inst)
    csrf = (await _login(app_client, user)).json()["csrf_token"]
    token = app_client.cookies[SECURE_COOKIE_NAME]

    missing = await app_client.post(LOGOUT)
    assert missing.status_code == 403
    wrong = await app_client.post(LOGOUT, headers={"x-csrf-token": "0" * 64})
    assert wrong.status_code == 403
    bad_origin = await app_client.post(
        LOGOUT, headers={"x-csrf-token": csrf, "origin": "https://evil.example"}
    )
    assert bad_origin.status_code == 403

    ok = await app_client.post(LOGOUT, headers={"x-csrf-token": csrf})
    assert ok.status_code == 204
    assert migrator.execute(
        "SELECT count(*) FROM user_session WHERE session_hash = %s", (token_hash(token),)
    ).fetchone() == (0,)
    app_client.cookies.set(SECURE_COOKIE_NAME, token)
    assert (await app_client.get(ME)).status_code == 401
    assert _audit(migrator, inst, "auth.logout")[0][:2] == ("auth.logout", "success")


async def test_login_rotates_session(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    user = make_user(make_institution("a"))
    await _login(app_client, user)
    first = app_client.cookies[SECURE_COOKIE_NAME]
    await _login(app_client, user)
    second = app_client.cookies[SECURE_COOKIE_NAME]
    assert first != second
    app_client.cookies.set(SECURE_COOKIE_NAME, first)
    assert (await app_client.get(ME)).status_code == 401


async def test_login_requires_allowed_origin(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    user = make_user(make_institution("a"))
    r = await app_client.post(
        LOGIN,
        json={"username": user["username"], "password": user["password"]},
        headers={"origin": "https://evil.example"},
    )
    assert r.status_code == 403


@pytest.mark.parametrize("column", ["idle_expires_at", "absolute_expires_at"])
async def test_session_expiry(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    migrator: psycopg.Connection,
    column: str,
) -> None:
    user = make_user(make_institution("a"))
    await _login(app_client, user)
    past = datetime.now(UTC) - timedelta(seconds=1)
    if column == "idle_expires_at":
        migrator.execute(
            "UPDATE user_session SET idle_expires_at = %s WHERE user_id = %s",
            (past, user["user_id"]),
        )
    else:
        migrator.execute(
            "UPDATE user_session SET idle_expires_at = %s, absolute_expires_at = %s WHERE user_id = %s",
            (past, past, user["user_id"]),
        )
    assert (await app_client.get(ME)).status_code == 401
    assert migrator.execute(
        "SELECT count(*) FROM user_session WHERE user_id = %s", (user["user_id"],)
    ).fetchone() == (0,)


async def test_login_rate_limited_after_failures(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    migrator: psycopg.Connection,
) -> None:
    user = make_user(make_institution("a"))
    for _ in range(3):
        assert (await _login(app_client, user, "wrong")).status_code == 401
    limited = await _login(app_client, user)  # correct password, still limited
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0
    assert (
        migrator.execute(
            "SELECT count(*) FROM audit_event WHERE action = 'auth.login' AND outcome = 'denied' "
            "AND details->>'reason' = 'rate_limited' AND occurred_at > now() - interval '1 minute'"
        ).fetchone()[0]
        >= 1
    )  # type: ignore[index]


# ---------------------------------------------------------------- machine tokens


def _machine_token(
    settings: Settings, institution: uuid.UUID, scopes: set[str], minutes: int = 5
) -> str:
    return machine_tokens.issue(
        settings, institution_id=institution, subject="test-client", scopes=scopes, minutes=minutes
    )


def test_machine_token_scope_and_lifetime(settings: Settings) -> None:
    inst = uuid.uuid4()
    token = _machine_token(settings, inst, {"customer:read"})
    principal = machine_tokens.verify(settings, token)
    assert principal.kind == "machine"
    assert principal.institution_id == inst
    assert principal.can("customer:read")
    assert not principal.can("audit:read")
    with pytest.raises(machine_tokens.MachineTokenError):
        _machine_token(settings, inst, {"admin:everything"})
    with pytest.raises(machine_tokens.MachineTokenError):
        _machine_token(
            settings, inst, {"customer:read"}, minutes=settings.machine_token_max_minutes + 1
        )


def test_machine_token_rejects_tampering_and_other_algorithms(settings: Settings) -> None:
    inst = uuid.uuid4()
    token = _machine_token(settings, inst, {"customer:read"})
    claims = jwt.decode(token, options={"verify_signature": False})
    forged_none = jwt.encode(claims, key=None, algorithm="none")  # type: ignore[arg-type]
    forged_key = jwt.encode(claims, "x" * 64, algorithm="HS256")
    long_lived = jwt.encode(
        {**claims, "exp": claims["iat"] + 24 * 3600},
        settings.machine_token_secret.get_secret_value(),
        algorithm="HS256",
    )
    for bad in (forged_none, forged_key, long_lived, token[:-2] + "xx"):
        with pytest.raises(machine_tokens.MachineTokenError):
            machine_tokens.verify(settings, bad)


async def test_bearer_not_accepted_from_browser_context(
    app_client: AsyncClient,
    settings: Settings,
    make_institution: Callable[[str], uuid.UUID],
) -> None:
    token = _machine_token(settings, make_institution("a"), {"customer:read"})
    # app_client sends an Origin header like a browser would
    r = await app_client.get(ME, headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 401


async def test_machine_tokens_cannot_use_browser_only_endpoints(
    app_client: AsyncClient,
    settings: Settings,
    make_institution: Callable[[str], uuid.UUID],
) -> None:
    token = _machine_token(settings, make_institution("m"), {"customer:read"})
    # A machine client sends no Origin; drop the browser-like default header.
    app_client.headers.pop("origin", None)
    for method, path in (("GET", ME), ("POST", "/api/v1/auth/logout")):
        r = await app_client.request(method, path, headers={"authorization": f"Bearer {token}"})
        assert r.status_code == 403, (method, path, r.text)
        assert r.headers["content-type"].startswith("application/problem+json")


async def test_unparsable_login_body_is_a_problem(app_client: AsyncClient) -> None:
    r = await app_client.post(
        "/api/v1/auth/login", content=b"\x00\x00\x00", headers={"content-type": "application/json"}
    )
    assert r.status_code in {400, 422}, r.text  # both documented on login
    assert r.headers["content-type"].startswith("application/problem+json")
