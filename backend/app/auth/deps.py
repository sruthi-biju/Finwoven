"""FastAPI dependencies: who is calling, CSRF/Origin protection and permission checks."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request

from app.auth import machine_tokens
from app.auth.principal import Principal
from app.auth.sessions import cookie_name, csrf_matches, resolve_session
from app.core.problems import Problem
from app.core.settings import Settings

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_HEADER = "x-csrf-token"


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def check_origin(request: Request, settings: Settings) -> None:
    """Unsafe browser requests must come from an allowed origin (defence in depth with CSRF)."""
    origin = request.headers.get("origin")
    if origin is None or origin not in settings.origins:
        raise Problem(403, "Request origin is not allowed.", title="Forbidden origin")


def _unauthorised() -> Problem:
    return Problem(401, "Authentication required.", headers={"WWW-Authenticate": "Bearer, Cookie"})


async def current_principal(request: Request) -> Principal:
    settings = get_app_settings(request)
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        if request.headers.get("cookie") or request.headers.get("origin"):
            raise Problem(401, "Bearer tokens are not accepted from browsers.")
        try:
            principal = machine_tokens.verify(settings, authorization[7:].strip())
        except machine_tokens.MachineTokenError:
            raise _unauthorised() from None
        request.state.principal = principal
        return principal

    token = request.cookies.get(cookie_name(settings))
    if not token:
        raise _unauthorised()
    principal_or_none = await resolve_session(request.app.state.pg_engine, settings, token)
    if principal_or_none is None:
        raise _unauthorised()
    if request.method in UNSAFE_METHODS:
        check_origin(request, settings)
        if not csrf_matches(settings, token, request.headers.get(CSRF_HEADER)):
            raise Problem(403, "Missing or invalid CSRF token.", title="CSRF check failed")
    request.state.principal = principal_or_none
    request.state.session_token = token
    return principal_or_none


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require(permission: str) -> Callable[[Principal], Awaitable[Principal]]:
    async def dependency(principal: CurrentPrincipal) -> Principal:
        if not principal.can(permission):
            raise Problem(403, "You do not have permission for this action.")
        return principal

    return dependency
