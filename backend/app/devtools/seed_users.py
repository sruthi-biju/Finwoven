"""`dev.py seed-users`: one synthetic user per role in the synthetic demo institution.

Passwords are random per device and written to var/seed-users.txt (git-ignored). Existing users
keep their password unless --reset-passwords is given. Runs as finwoven_migrator.
"""

from __future__ import annotations

import os
import secrets
import uuid
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from app.auth.passwords import hash_password
from app.core.settings import REPO_ROOT, get_settings
from app.intelligence import rules

DEMO_INSTITUTION_CODE = "demo-bank"
DEMO_INSTITUTION_NAME = "Demo Bank (synthetic)"
# uuid5 keeps the demo institution id stable across devices without storing it anywhere.
DEMO_INSTITUTION_ID = uuid.uuid5(uuid.NAMESPACE_URL, "finwoven:institution:demo-bank")
ROLES = ("rm", "manager", "compliance", "admin")
CREDENTIALS_FILE = REPO_ROOT / "var" / "seed-users.txt"


def ensure_demo_institution(conn: psycopg.Connection) -> uuid.UUID:
    conn.execute(
        "INSERT INTO institution (institution_id, code, name) VALUES (%s, %s, %s) "
        "ON CONFLICT (institution_id) DO NOTHING",
        (DEMO_INSTITUTION_ID, DEMO_INSTITUTION_CODE, DEMO_INSTITUTION_NAME),
    )
    return DEMO_INSTITUTION_ID


def ensure_default_rule_sets(conn: psycopg.Connection, institution_id: uuid.UUID) -> None:
    """v1 of every engine's rules, marked as the seed's illustrative, uncalibrated values
    (approval_basis seed_illustrative: nobody approved them). Skipped for an engine that already
    has any version, so a reviewer's later versions are never touched."""
    for engine in rules.ENGINES:
        conn.execute(
            "INSERT INTO rule_set (institution_id, engine, version, thresholds, label, status,"
            " approval_basis, approved_at)"
            " SELECT %s, %s, 1, %s, %s, 'approved', 'seed_illustrative', now()"
            " WHERE NOT EXISTS (SELECT 1 FROM rule_set WHERE institution_id = %s AND engine = %s)",
            (
                institution_id,
                engine,
                Jsonb(rules.default_thresholds(engine)),
                rules.SEED_LABEL,
                institution_id,
                engine,
            ),
        )


def run(
    *,
    database: str | None = None,
    reset_passwords: bool = False,
    credentials_file: Path = CREDENTIALS_FILE,
) -> int:
    settings = get_settings()
    lines: list[str] = []
    with psycopg.connect(settings.pg_conninfo("migrator", database=database)) as conn:
        institution_id = ensure_demo_institution(conn)
        ensure_default_rule_sets(conn, institution_id)
        for role in ROLES:
            username = f"{role}.demo"
            existing = conn.execute(
                "SELECT user_id FROM app_user WHERE username = %s", (username,)
            ).fetchone()
            if existing and not reset_passwords:
                lines.append(f"{username}\t(unchanged)")
                continue
            password = secrets.token_urlsafe(18)
            if existing:
                conn.execute(
                    "UPDATE app_user SET password_hash = %s, updated_at = now() "
                    "WHERE username = %s",
                    (hash_password(password), username),
                )
            else:
                conn.execute(
                    "INSERT INTO app_user (user_id, institution_id, username, display_name, role, "
                    "password_hash) VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        uuid.uuid4(),
                        institution_id,
                        username,
                        f"Synthetic {role.upper()} user",
                        role,
                        hash_password(password),
                    ),
                )
            lines.append(f"{username}\t{password}")
    credentials_file.parent.mkdir(parents=True, exist_ok=True)
    previous = {}
    if credentials_file.exists():
        for line in credentials_file.read_text(encoding="utf-8").splitlines():
            if "\t" in line and not line.startswith("#"):
                user, pw = line.split("\t", 1)
                previous[user] = pw
    unknown = "(unknown: rerun with --reset-passwords)"
    merged = []
    for line in lines:
        user, pw = line.split("\t", 1)
        merged.append(f"{user}\t{previous.get(user, unknown) if pw == '(unchanged)' else pw}")
    credentials_file.write_text(
        "# Synthetic demo users for this device only. Never commit or share.\n"
        + "\n".join(merged)
        + "\n",
        encoding="utf-8",
    )
    if os.name != "nt":
        credentials_file.chmod(0o600)
    print(f"institution {DEMO_INSTITUTION_CODE} ({institution_id})")
    for line in lines:
        state = "unchanged" if line.endswith("(unchanged)") else "password set"
        print(f"  {line.split(chr(9))[0]}: {state}")
    print(f"passwords: {credentials_file}")
    return 0
