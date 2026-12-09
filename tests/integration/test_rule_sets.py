"""Versioned intelligence rules (Phase 3 S1, handbook §8): seed v1 is marked illustrative,
drafts are validated, only compliance approves, never its own draft, approval retires the
previous version, every write is audited, and institutions cannot see each other's rules."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest
from httpx import AsyncClient

from app.devtools.seed_users import ensure_default_rule_sets
from app.intelligence import rules

pytestmark = pytest.mark.integration

URL = "/api/v1/rule-sets"


async def _login(client: AsyncClient, user: dict[str, object]) -> str:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


def test_seed_rules_are_marked_illustrative(
    migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("rules-seed")
    ensure_default_rule_sets(migrator, inst)
    ensure_default_rule_sets(migrator, inst)  # idempotent
    rows = migrator.execute(
        "SELECT engine, version, status, approval_basis, approved_by, label FROM rule_set"
        " WHERE institution_id = %s ORDER BY engine",
        (inst,),
    ).fetchall()
    assert [r[0] for r in rows] == sorted(rules.ENGINES)
    for _engine, version, status, basis, approved_by, label in rows:
        assert (version, status, basis, approved_by) == (1, "approved", "seed_illustrative", None)
        assert "illustrative" in label and "uncalibrated" in label


def test_threshold_validation() -> None:
    assert rules.validate_thresholds("churn", {}) == rules.ChurnRules()
    with pytest.raises(ValueError, match="no_action"):
        rules.validate_thresholds("next_best_action", {"priority": ["resolve_complaint"]})
    with pytest.raises(ValueError, match="activity_drop_ratio"):
        rules.validate_thresholds("churn", {"activity_drop_ratio": "1.5"})
    with pytest.raises(ValueError, match="unknown_threshold"):
        rules.validate_thresholds("churn", {"unknown_threshold": 1})
    with pytest.raises(ValueError, match="attention_signals"):
        rules.validate_thresholds("churn", {"watch_signals": 3, "attention_signals": 2})


async def test_draft_and_four_eyes_approval(
    app_client: AsyncClient,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    inst, other = make_institution("rules"), make_institution("rules-other")
    ensure_default_rule_sets(migrator, inst)
    ensure_default_rule_sets(migrator, other)
    author, approver, rm = (
        make_user(inst, "compliance"),
        make_user(inst, "compliance"),
        make_user(inst, "rm"),
    )

    # Relationship managers can neither read nor write rules.
    await _login(app_client, rm)
    assert (await app_client.get(URL)).status_code == 403

    csrf = await _login(app_client, author)
    bad = await app_client.post(
        URL,
        json={"engine": "churn", "label": "bad", "thresholds": {"activity_drop_ratio": "2"}},
        headers={"x-csrf-token": csrf},
    )
    assert bad.status_code == 400
    r = await app_client.post(
        URL,
        json={"engine": "churn", "label": "v2 trial", "thresholds": {"window_days": 60}},
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 201, r.text
    draft = r.json()
    assert (draft["version"], draft["status"], draft["approval_basis"]) == (2, "draft", None)
    assert draft["thresholds"]["window_days"] == 60
    assert draft["thresholds"]["activity_drop_ratio"] == "0.5"  # defaults filled in, exact

    # The author cannot approve their own draft.
    own = await app_client.post(
        f"{URL}/{draft['rule_set_id']}/approve", json={}, headers={"x-csrf-token": csrf}
    )
    assert own.status_code == 403

    csrf = await _login(app_client, approver)
    ok = await app_client.post(
        f"{URL}/{draft['rule_set_id']}/approve",
        json={"note": "trial window"},
        headers={"x-csrf-token": csrf},
    )
    assert ok.status_code == 200, ok.text
    assert (ok.json()["status"], ok.json()["approval_basis"]) == ("approved", "reviewer")
    again = await app_client.post(
        f"{URL}/{draft['rule_set_id']}/approve", json={}, headers={"x-csrf-token": csrf}
    )
    assert again.status_code == 409

    listed = (await app_client.get(URL, params={"engine": "churn"})).json()
    assert [(x["version"], x["status"]) for x in listed] == [(2, "approved"), (1, "retired")]
    # The other institution's rules are invisible and unchanged.
    other_rows = migrator.execute(
        "SELECT rule_set_id, status FROM rule_set WHERE institution_id = %s AND engine = 'churn'",
        (other,),
    ).fetchall()
    assert [r[1] for r in other_rows] == ["approved"]
    assert other_rows[0][0] not in {x["rule_set_id"] for x in listed}

    actions = migrator.execute(
        "SELECT action FROM audit_event WHERE institution_id = %s AND target_type = 'rule_set'"
        " ORDER BY occurred_at",
        (inst,),
    ).fetchall()
    assert [a[0] for a in actions] == ["rules.draft.created", "rules.approved"]


def test_database_enforces_four_eyes(
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    inst = make_institution("rules-db")
    user = make_user(inst, "compliance")["user_id"]
    with pytest.raises(psycopg.errors.CheckViolation):
        migrator.execute(
            "INSERT INTO rule_set (institution_id, engine, version, thresholds, label, status,"
            " created_by, approval_basis, approved_at, approved_by)"
            " VALUES (%s, 'needs', 1, '{}', 'x', 'approved', %s, 'reviewer', now(), %s)",
            (inst, user, user),
        )
