"""Alembic environment: runs as finwoven_migrator against the database named in settings.

`-x database=<name>` targets another database (tests use finwoven_test).
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.settings import get_settings

config = context.config


def run_migrations_online() -> None:
    settings = get_settings()
    database = config.attributes.get("database") or context.get_x_argument(as_dictionary=True).get(
        "database", settings.pg_db
    )
    url = settings.pg_url("migrator", database=database)
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline SQL generation is not supported; run against a database")
run_migrations_online()
