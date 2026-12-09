"""`dev.py init-db`: create roles and databases (idempotent), then check Neo4j credentials.

Roles (GOV-01, GOV-02):
- finwoven_migrator: owns the databases and schema; runs migrations and admin seeding. No superuser,
  no CREATEDB/CREATEROLE, no BYPASSRLS.
- finwoven_app: API role. DML only on tables granted by migrations; subject to row-level security.
- finwoven_worker: worker role. DML only on outbox/projection tables; subject to row-level security.
"""

from __future__ import annotations

import sys

import psycopg
from neo4j import GraphDatabase
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.core.settings import PgRole, Settings, get_settings

ROLES: tuple[PgRole, ...] = ("migrator", "app", "worker")


def _superuser_conninfo(settings: Settings, database: str = "postgres") -> str:
    return make_conninfo(
        host=settings.pg_host,
        port=settings.pg_port,
        dbname=database,
        user=settings.pg_superuser,
        password=settings.pg_superuser_password.get_secret_value(),
        application_name="finwoven-init-db",
    )


def ensure_roles(conn: psycopg.Connection, settings: Settings) -> list[str]:
    actions: list[str] = []
    for role in ROLES:
        name = f"finwoven_{role}"
        password = settings.pg_password(role)
        if not password:
            raise SystemExit(
                f"FINWOVEN_PG_{role.upper()}_PASSWORD is empty; run dev.py init-secrets"
            )
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        conn.execute(
            sql.SQL(
                "{} ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS"
            ).format(sql.SQL(verb), sql.Identifier(name), sql.Literal(password))
        )
        actions.append(
            f"{verb.lower()}d role {name}" if verb == "CREATE" else f"updated role {name}"
        )
    return actions


def ensure_database(conn: psycopg.Connection, database: str) -> str:
    exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,)).fetchone()
    if not exists:
        conn.execute(
            sql.SQL(
                "CREATE DATABASE {} OWNER finwoven_migrator ENCODING 'UTF8' TEMPLATE template0"
            ).format(sql.Identifier(database))
        )
    ident = sql.Identifier(database)
    conn.execute(sql.SQL("ALTER DATABASE {} OWNER TO finwoven_migrator").format(ident))
    conn.execute(sql.SQL("ALTER DATABASE {} SET timezone TO 'UTC'").format(ident))
    conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(ident))
    conn.execute(
        sql.SQL("GRANT CONNECT, TEMPORARY ON DATABASE {} TO finwoven_migrator").format(ident)
    )
    conn.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO finwoven_app, finwoven_worker").format(ident)
    )
    return f"{'created' if not exists else 'checked'} database {database}"


def harden_schema(settings: Settings, database: str) -> None:
    with psycopg.connect(_superuser_conninfo(settings, database), autocommit=True) as conn:
        conn.execute("ALTER SCHEMA public OWNER TO finwoven_migrator")
        conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        conn.execute("GRANT USAGE ON SCHEMA public TO finwoven_app, finwoven_worker")


def check_neo4j(settings: Settings) -> str:
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as driver:
        driver.verify_connectivity()
        info = driver.get_server_info()
    return f"neo4j reachable at {settings.neo4j_uri} (agent {info.agent})"


def run(*, skip_neo4j: bool = False) -> int:
    settings = get_settings()
    if not settings.pg_superuser_password.get_secret_value():
        print("FINWOVEN_PG_SUPERUSER_PASSWORD is empty", file=sys.stderr)
        return 2
    with psycopg.connect(_superuser_conninfo(settings), autocommit=True) as conn:
        for line in ensure_roles(conn, settings):
            print(line)
        for database in (settings.pg_db, settings.pg_test_db):
            print(ensure_database(conn, database))
    for database in (settings.pg_db, settings.pg_test_db):
        harden_schema(settings, database)
        print(f"hardened schema public in {database}")
    if not skip_neo4j:
        print(check_neo4j(settings))
    return 0
