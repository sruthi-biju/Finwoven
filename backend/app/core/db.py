"""Async PostgreSQL access (SQLAlchemy 2 async + psycopg 3).

Every tenant-scoped statement runs inside `tenant_transaction`, which sets
`finwoven.institution_id` with set_config(..., is_local => true), the function form of
SET LOCAL, so row-level security (ADR-017) scopes the whole transaction and nothing leaks
to the next pooled use of the connection.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.settings import PgRole, Settings

INSTITUTION_SETTING = "finwoven.institution_id"


def create_engine_for(
    settings: Settings, role: PgRole, *, database: str | None = None
) -> AsyncEngine:
    return create_async_engine(
        settings.pg_url(role, database=database),
        pool_size=settings.pg_pool_size,
        max_overflow=0,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args={"application_name": f"finwoven-{role}"},
    )


async def set_institution(conn: AsyncConnection, institution_id: UUID) -> None:
    await conn.execute(
        text("SELECT set_config(:name, :value, true)"),
        {"name": INSTITUTION_SETTING, "value": str(institution_id)},
    )


@asynccontextmanager
async def tenant_transaction(
    engine: AsyncEngine, institution_id: UUID
) -> AsyncIterator[AsyncConnection]:
    """One transaction scoped to one institution by row-level security."""
    async with engine.begin() as conn:
        await set_institution(conn, institution_id)
        yield conn


@asynccontextmanager
async def unscoped_transaction(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """A transaction with no institution set: RLS-protected tables return no rows."""
    async with engine.begin() as conn:
        yield conn


def current_version(alias: str) -> str:
    """SQL predicate for the current version of a bitemporal row: open system interval and a
    half-open valid interval that contains today. `alias` is a fixed table alias, never input."""
    if not alias.isidentifier():
        raise ValueError("alias must be a plain identifier")
    return (
        f"{alias}.system_to IS NULL AND {alias}.valid_from <= current_date "
        f"AND ({alias}.valid_to IS NULL OR {alias}.valid_to > current_date)"
    )
