"""FastAPI application factory (async-first, ADR-020)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import (
    actions,
    admin,
    assistant,
    auth,
    customers,
    health,
    identity,
    insights,
    overview,
    portfolio,
    rules,
    tools,
)
from app.assistant.llm import create_adapter
from app.auth.rate_limit import SlidingWindowLimiter
from app.core.db import create_engine_for
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.problems import install_problem_handlers
from app.core.settings import Settings, assert_synthetic, get_settings
from app.corrections import api as corrections_api
from app.education import api as education_api
from app.graph.driver import GraphReader, create_driver
from app.market_intelligence import api as research_api
from app.wealth import api as wealth_api
from app.wealth import erasure_api as wealth_erasure
from app.wealth import governance as wealth_governance
from app.wealth import matching_api as wealth_matching
from app.wealth import plans_api as wealth_plans
from app.wealth import tools_api as wealth_tools
from app.wealth import tracking_api as wealth_tracking
from app.web import mount_web

log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    assert_synthetic(settings)
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.pg_engine = create_engine_for(settings, "app")
        app.state.neo4j_driver = create_driver(settings)
        app.state.graph_reader = GraphReader(app.state.neo4j_driver, settings.neo4j_database)
        app.state.llm_adapter = create_adapter(settings, app.state.pg_engine)
        app.state.login_limiter = SlidingWindowLimiter(
            settings.login_max_attempts, settings.login_window_seconds
        )
        log.info("startup", env=settings.env, data_mode=settings.data_mode)
        try:
            yield
        finally:
            await app.state.neo4j_driver.close()
            await app.state.pg_engine.dispose()
            log.info("shutdown")

    app = FastAPI(
        title="Finwoven API",
        version="0.0.1",
        description="Finwoven API. Synthetic data only.",
        lifespan=lifespan,
        docs_url=None,  # Swagger UI needs inline scripts/CDN, which the strict CSP forbids
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    install_problem_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(customers.router)
    app.include_router(identity.router)
    app.include_router(admin.router)
    app.include_router(rules.router)
    app.include_router(insights.router)
    app.include_router(portfolio.router)
    app.include_router(overview.router)
    app.include_router(actions.router)
    app.include_router(tools.router)
    app.include_router(assistant.router)
    app.include_router(corrections_api.router)
    # Wealth (P1) routes are always registered; with FINWOVEN_FEATURE_WEALTH off they answer 404.
    app.include_router(wealth_api.router)
    app.include_router(wealth_governance.router)
    app.include_router(wealth_erasure.router)
    app.include_router(research_api.router)
    app.include_router(wealth_matching.router)
    app.include_router(wealth_plans.router)
    app.include_router(wealth_tools.router)
    app.include_router(wealth_tracking.router)
    app.include_router(education_api.router)
    if settings.serve_web:
        mount_web(app, settings.web_dist)  # last: its catch-all must not shadow API routes
    return app
