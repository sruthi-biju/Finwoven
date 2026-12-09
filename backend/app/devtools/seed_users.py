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
from app.education import content as education_content
from app.intelligence import rules
from app.suitability import policy as suitability_policy
from app.suitability.questionnaire import definition_v1
from app.wealth import allocation_policy

DEMO_INSTITUTION_CODE = "demo-bank"
DEMO_INSTITUTION_NAME = "Demo Bank (synthetic)"
# uuid5 keeps the demo institution id stable across devices without storing it anywhere.
DEMO_INSTITUTION_ID = uuid.uuid5(uuid.NAMESPACE_URL, "finwoven:institution:demo-bank")
ROLES = ("rm", "manager", "compliance", "admin", "adviser")
CREDENTIALS_FILE = REPO_ROOT / "var" / "seed-users.txt"


def ensure_demo_institution(conn: psycopg.Connection) -> uuid.UUID:
    conn.execute(
        "INSERT INTO institution (institution_id, code, name) VALUES (%s, %s, %s) "
        "ON CONFLICT (institution_id) DO NOTHING",
        (DEMO_INSTITUTION_ID, DEMO_INSTITUTION_CODE, DEMO_INSTITUTION_NAME),
    )
    return DEMO_INSTITUTION_ID


def ensure_demo_scope(conn: psycopg.Connection, institution_id: uuid.UUID) -> str | None:
    """Link the demo RM user to the synthetic RM with the most customers assigned today, and the
    demo manager to that RM's branch (Phase 4 customer scope). Returns the RM key, or None when
    no data is loaded yet (`dev.py seed` runs this again after loading)."""
    row = conn.execute(
        "SELECT r.rm_key, r.branch_code FROM rm_assignment a"
        " JOIN relationship_manager r ON r.institution_id = a.institution_id AND r.rm_id = a.rm_id"
        " WHERE a.institution_id = %s AND a.system_to IS NULL AND a.valid_from <= CURRENT_DATE"
        "   AND (a.valid_to IS NULL OR a.valid_to > CURRENT_DATE)"
        " GROUP BY r.rm_key, r.branch_code ORDER BY count(*) DESC, r.rm_key LIMIT 1",
        (institution_id,),
    ).fetchone()
    if row is None:
        return None
    rm_key, branch = row
    conn.execute(
        "UPDATE app_user SET rm_key = %s WHERE institution_id = %s AND role = 'rm'"
        " AND username = 'rm.demo'",
        (rm_key, institution_id),
    )
    conn.execute(
        "UPDATE app_user SET branch_code = %s WHERE institution_id = %s AND role = 'manager'"
        " AND username = 'manager.demo'",
        (branch, institution_id),
    )
    return str(rm_key)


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


def ensure_default_education(conn: psycopg.Connection, institution_id: uuid.UUID) -> None:
    """Education seed (5D): one illustrative card per topic (approved, seed_illustrative) and
    knowledge forms A and B (status illustrative). Skipped per topic or form when any version
    exists, so later versions are never touched."""
    for topic in education_content.TOPICS:
        card = education_content.CARDS[topic]
        conn.execute(
            "INSERT INTO education_content (institution_id, topic, version, title, body, label,"
            " status, approval_basis, approved_at)"
            " SELECT %s, %s, 1, %s, %s, %s, 'approved', 'seed_illustrative', now()"
            " WHERE NOT EXISTS (SELECT 1 FROM education_content WHERE institution_id = %s"
            " AND topic = %s)",
            (
                institution_id,
                topic,
                card["title"],
                Jsonb(card["body"]),
                education_content.SEED_LABEL,
                institution_id,
                topic,
            ),
        )
    for variant in ("A", "B"):
        conn.execute(
            "INSERT INTO knowledge_form (institution_id, version, variant, status, definition)"
            " SELECT %s, 1, %s, %s, %s WHERE NOT EXISTS (SELECT 1 FROM knowledge_form"
            " WHERE institution_id = %s AND variant = %s)",
            (
                institution_id,
                variant,
                education_content.FORM_STATUS,
                Jsonb(education_content.form_definition(variant)),
                institution_id,
                variant,
            ),
        )


def ensure_default_wealth(conn: psycopg.Connection, institution_id: uuid.UUID) -> None:
    """Wealth seed: questionnaire v1 (status illustrative: not validated), suitability policy v1
    (5A) and allocation policy v1 (5C), both approval_basis seed_illustrative: uncalibrated,
    nobody approved them. Each is
    skipped when any version exists, so later versions are never touched."""
    conn.execute(
        "INSERT INTO questionnaire_version (institution_id, version, status, definition)"
        " SELECT %s, 1, 'illustrative', %s"
        " WHERE NOT EXISTS (SELECT 1 FROM questionnaire_version WHERE institution_id = %s)",
        (institution_id, Jsonb(definition_v1()), institution_id),
    )
    conn.execute(
        "INSERT INTO suitability_policy (institution_id, version, thresholds, label, status,"
        " approval_basis, approved_at)"
        " SELECT %s, 1, %s, %s, 'approved', 'seed_illustrative', now()"
        " WHERE NOT EXISTS (SELECT 1 FROM suitability_policy WHERE institution_id = %s)",
        (
            institution_id,
            Jsonb(suitability_policy.seed_thresholds()),
            suitability_policy.SEED_LABEL,
            institution_id,
        ),
    )
    conn.execute(
        "INSERT INTO allocation_policy (institution_id, version, settings, label, status,"
        " approval_basis, approved_at)"
        " SELECT %s, 1, %s, %s, 'approved', 'seed_illustrative', now()"
        " WHERE NOT EXISTS (SELECT 1 FROM allocation_policy WHERE institution_id = %s)",
        (
            institution_id,
            Jsonb(allocation_policy.seed_settings()),
            allocation_policy.SEED_LABEL,
            institution_id,
        ),
    )
    ensure_default_education(conn, institution_id)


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
        ensure_default_wealth(conn, institution_id)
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
        linked = ensure_demo_scope(conn, institution_id)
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
    if linked:
        print(f"rm.demo sees the customers of RM {linked}; manager.demo sees that RM's branch")
    else:
        print("no customers loaded yet: run `dev.py seed` (it links the demo RM afterwards)")
    return 0
