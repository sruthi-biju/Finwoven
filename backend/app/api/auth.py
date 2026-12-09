"""Login, logout and current user (ADR-013)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from app.audit.recorder import record, record_pre_auth
from app.auth.deps import CurrentPrincipal, check_origin, get_app_settings
from app.auth.identity import IdentityProvider, LocalPasswordProvider
from app.auth.principal import Principal
from app.auth.rate_limit import SlidingWindowLimiter
from app.auth.sessions import cookie_name, create_session, csrf_token, delete_session
from app.core.db import tenant_transaction, unscoped_transaction
from app.core.problems import Problem, problem_responses
from app.core.settings import Settings

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


class LoginRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserView(BaseModel):
    user_id: str
    username: str
    display_name: str
    role: Literal["rm", "manager", "compliance", "admin", "adviser"]
    permissions: list[str]
    features: list[Literal["wealth"]] = Field(
        default_factory=list, description="Optional modules switched on for this deployment"
    )


class SessionView(BaseModel):
    user: UserView
    csrf_token: str


def identity_provider(request: Request) -> IdentityProvider:
    provider: IdentityProvider = getattr(
        request.app.state, "identity_provider", None
    ) or LocalPasswordProvider(request.app.state.pg_engine)
    return provider


def limiter(request: Request) -> SlidingWindowLimiter:
    lim: SlidingWindowLimiter = request.app.state.login_limiter
    return lim


def _user_view(p: Principal, settings: Settings) -> UserView:
    return UserView(
        user_id=p.subject,
        username=p.username or "",
        display_name=p.display_name or "",
        role=p.role,
        permissions=sorted(p.permissions),
        features=["wealth"] if settings.feature_wealth else [],
    )


GENERIC_LOGIN_FAILURE = "Invalid username or password."


@router.post(
    "/login",
    response_model=SessionView,
    operation_id="login",
    responses=problem_responses(400, 401, 403, 422, 429),
)
async def login(  # noqa: PLR0917 - FastAPI injects these by name
    body: LoginRequest,
    request: Request,
    response: Response,
    settings: SettingsDep,
    provider: Annotated[IdentityProvider, Depends(identity_provider)],
    lim: Annotated[SlidingWindowLimiter, Depends(limiter)],
) -> SessionView:
    check_origin(request, settings)
    engine = request.app.state.pg_engine
    username = body.username.strip().lower()
    client_ip = request.client.host if request.client else "unknown"
    keys = (f"user:{username}", f"ip:{client_ip}")

    wait = lim.retry_after(*keys)
    if wait:
        async with unscoped_transaction(engine) as conn:
            await record_pre_auth(
                conn,
                institution_id=None,
                actor_id=None,
                action="auth.login",
                outcome="denied",
                details={"reason": "rate_limited"},
            )
        raise Problem(
            429, "Too many login attempts. Try again later.", headers={"Retry-After": str(wait)}
        )

    attempt = await provider.authenticate(username, body.password)
    if attempt.user is None:
        lim.hit(*keys)
        async with unscoped_transaction(engine) as conn:
            await record_pre_auth(
                conn,
                institution_id=attempt.known_institution_id,
                actor_id=None,
                action="auth.login",
                outcome="failure",
                details={"reason": "invalid_credentials"},
            )
        raise Problem(401, GENERIC_LOGIN_FAILURE, title="Login failed")

    lim.reset(f"user:{username}")
    # Rotation: a session presented with the login request is ended before a new one starts.
    old_token = request.cookies.get(cookie_name(settings))
    if old_token:
        await delete_session(engine, attempt.user.institution_id, old_token)
    session = await create_session(engine, settings, attempt.user)
    async with tenant_transaction(engine, attempt.user.institution_id) as conn:
        await record(
            conn,
            institution_id=attempt.user.institution_id,
            actor_type="user",
            actor_id=str(attempt.user.user_id),
            action="auth.login",
            outcome="success",
        )
    max_age = settings.session_absolute_hours * 3600
    response.set_cookie(
        cookie_name(settings),
        session.token,
        max_age=max_age,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return SessionView(
        user=_user_view(session.principal, settings), csrf_token=csrf_token(settings, session.token)
    )


@router.post(
    "/logout", status_code=204, operation_id="logout", responses=problem_responses(401, 403)
)
async def logout(request: Request, principal: CurrentPrincipal, settings: SettingsDep) -> Response:
    if principal.kind != "user":
        raise Problem(403, "Only browser sessions can log out.")
    engine = request.app.state.pg_engine
    await delete_session(engine, principal.institution_id, request.state.session_token)
    async with tenant_transaction(engine, principal.institution_id) as conn:
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action="auth.logout",
            outcome="success",
        )
    response = Response(status_code=204)
    response.delete_cookie(
        cookie_name(settings),
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return response


@router.get(
    "/me", response_model=SessionView, operation_id="me", responses=problem_responses(401, 403)
)
async def me(request: Request, principal: CurrentPrincipal, settings: SettingsDep) -> SessionView:
    if principal.kind != "user":
        raise Problem(403, "Only browser sessions have a user profile.")
    return SessionView(
        user=_user_view(principal, settings),
        csrf_token=csrf_token(settings, request.state.session_token),
    )
