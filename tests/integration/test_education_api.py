"""Wealth 5D API (WEALTH-05, handbook §18.12 "Education"): sessions and checks need consent and
respect opt-out; checks are scored server-side without exposing the key and missing answers are
not wrong; no action is a recorded, counted choice; the awareness report covers only the
caller's scope and suppresses small cells; content needs four-eyes approval. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from test_wealth_api import PURPOSE, _login, _post

from app.devtools.seed_users import ensure_default_wealth

pytestmark = pytest.mark.integration


@pytest.fixture
def world(
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> dict[str, Any]:
    inst = seed_institution("educ", seed=17)
    ensure_default_wealth(migrator, inst)
    row = migrator.execute(
        "SELECT p.party_key FROM party p JOIN rm_assignment a"
        " ON a.institution_id = p.institution_id AND a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_to IS NULL"
        " WHERE p.institution_id = %s AND p.party_kind = 'person'"
        " AND NOT EXISTS (SELECT 1 FROM party_merge m WHERE m.merged_party_id = p.party_id"
        "                 AND m.system_to IS NULL)"
        " ORDER BY p.party_key LIMIT 1",
        (inst,),
    ).fetchone()
    assert row is not None
    key = row[0]
    rm_key, _branch = rm_of(inst, key)
    return {
        "inst": inst,
        "key": key,
        "rm": make_user(inst, "rm", rm_key=rm_key),
        "other_rm": make_user(inst, "rm", rm_key="RM-NOBODY"),
        "compliance": make_user(inst, "compliance"),
        "compliance2": make_user(inst, "compliance"),
    }


async def _forms(client: AsyncClient, base: str) -> dict[str, Any]:
    out = (await client.get(f"{base}/education")).json()
    return {f["variant"]: f for f in out["forms"]}


async def test_consent_opt_out_scoring_and_no_action(
    wealth_client: AsyncClient, world: dict[str, Any], migrator: psycopg.Connection
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    out = (await wealth_client.get(f"{base}/education")).json()
    assert out["consent_granted"] is False and out["offered"] == []
    # The answer key never leaves the server.
    assert all("correct" not in q for f in out["forms"] for q in f["questions"].values())
    content_id = migrator.execute(
        "SELECT content_id FROM education_content WHERE institution_id = %s AND topic = 'fees'",
        (world["inst"],),
    ).fetchone()[0]
    r = await _post(wealth_client, h, f"{base}/education/sessions", {"content_ids": [content_id]})
    assert r.status_code == 409  # no consent
    r = await _post(
        wealth_client, h, f"{base}/choices", {"choice": "no_action", "voluntary_confirmed": True}
    )
    assert r.status_code == 409

    assert (
        await _post(wealth_client, h, f"{base}/consent", {"status": "granted"})
    ).status_code == 201
    out = (await wealth_client.get(f"{base}/education")).json()
    assert len(out["offered"]) == 7
    r = await _post(wealth_client, h, f"{base}/education/sessions", {"content_ids": [content_id]})
    assert r.status_code == 201, r.text

    forms = await _forms(wealth_client, base)
    key_a = migrator.execute(
        "SELECT definition FROM knowledge_form WHERE institution_id = %s AND variant = 'A'",
        (world["inst"],),
    ).fetchone()[0]["questions"]
    key_b = migrator.execute(
        "SELECT definition FROM knowledge_form WHERE institution_id = %s AND variant = 'B'",
        (world["inst"],),
    ).fetchone()[0]["questions"]
    topics = list(key_a)
    # Pre on form A: 4 answered, 2 right, 3 skipped (not counted as wrong).
    wrong = {t: next(o for o in key_a[t]["options"] if o != key_a[t]["correct"]) for t in topics}
    pre = {
        topics[0]: key_a[topics[0]]["correct"],
        topics[1]: key_a[topics[1]]["correct"],
        topics[2]: wrong[topics[2]],
        topics[3]: wrong[topics[3]],
    }
    r = await _post(
        wealth_client,
        h,
        f"{base}/education/attempts",
        {"form_id": forms["A"]["form_id"], "phase": "pre", "answers": pre},
    )
    assert r.status_code == 201, r.text
    post = {t: key_b[t]["correct"] for t in topics}
    r = await _post(
        wealth_client,
        h,
        f"{base}/education/attempts",
        {"form_id": forms["B"]["form_id"], "phase": "post", "answers": post},
    )
    assert r.status_code == 201, r.text
    r = await _post(
        wealth_client,
        h,
        f"{base}/education/attempts",
        {"form_id": forms["B"]["form_id"], "phase": "post", "answers": {"fees": "not-an-option"}},
    )
    assert r.status_code == 400

    r = await _post(
        wealth_client, h, f"{base}/choices", {"choice": "no_action", "voluntary_confirmed": False}
    )
    assert r.status_code == 400  # only the customer's own decision is recorded
    r = await _post(
        wealth_client, h, f"{base}/choices", {"choice": "no_action", "voluntary_confirmed": True}
    )
    assert r.status_code == 201, r.text

    out = (await wealth_client.get(f"{base}/education")).json()
    by_phase = {a["phase"]: a for a in out["attempts"]}
    assert by_phase["pre"]["answered"] == 4 and by_phase["pre"]["correct"] == 2
    assert by_phase["pre"]["score_bps"] == 5000 and by_phase["pre"]["complete"] is False
    assert by_phase["post"]["score_bps"] == 10000
    assert out["gain_points"] == "50.00"
    assert out["choices"][0]["choice"] == "no_action"

    # Opt-out: no new sessions or checks, nothing offered; a choice is still recordable.
    r = await _post(wealth_client, h, f"{base}/education/preference", {"status": "opted_out"})
    assert r.status_code == 201
    out = (await wealth_client.get(f"{base}/education")).json()
    assert out["opted_out"] is True and out["offered"] == []
    r = await _post(wealth_client, h, f"{base}/education/sessions", {"content_ids": [content_id]})
    assert r.status_code == 409
    r = await _post(
        wealth_client,
        h,
        f"{base}/education/attempts",
        {"form_id": forms["A"]["form_id"], "phase": "pre", "answers": {}},
    )
    assert r.status_code == 409
    r = await _post(
        wealth_client, h, f"{base}/choices", {"choice": "keep_saving", "voluntary_confirmed": True}
    )
    assert r.status_code == 201
    r = await _post(wealth_client, h, f"{base}/education/preference", {"status": "opted_in"})
    assert r.status_code == 201
    assert (await wealth_client.get(f"{base}/education")).json()["opted_out"] is False


async def test_scope_awareness_and_flag_off(
    wealth_client: AsyncClient, app_client: AsyncClient, world: dict[str, Any]
) -> None:
    base = f"/api/v1/customers/{world['key']}/wealth"
    h = await _login(wealth_client, world["other_rm"])
    assert (await wealth_client.get(f"{base}/education")).status_code == 404
    r = await _post(wealth_client, h, f"{base}/education/preference", {"status": "opted_out"})
    assert r.status_code == 404
    # The other RM's report covers none of this RM's customers.
    rep = (await wealth_client.get("/api/v1/wealth/awareness")).json()
    assert rep["customers"] == 0 and rep["participants"] == 0

    h = await _login(wealth_client, world["rm"])
    assert (
        await _post(wealth_client, h, f"{base}/consent", {"status": "granted"})
    ).status_code == 201
    rep = (await wealth_client.get("/api/v1/wealth/awareness")).json()
    assert rep["customers"] == 1 and rep["min_cell"] == 5
    # One customer: every cell is suppressed, not shown as zero or as an individual.
    assert rep["knowledge"]["paired_n"] is None
    assert rep["informed_choice"]["rate_bps"] is None
    assert "not evidence that education caused" in rep["disclaimer"]

    h = await _login(wealth_client, world["compliance"])
    assert (await wealth_client.get("/api/v1/wealth/awareness")).status_code == 403  # no purpose
    assert (await wealth_client.get("/api/v1/wealth/awareness", headers=PURPOSE)).status_code == 200

    h = await _login(app_client, world["rm"])
    assert (await app_client.get(f"{base}/education")).status_code == 404
    assert (await app_client.get("/api/v1/wealth/awareness")).status_code == 404


async def test_content_needs_four_eyes(wealth_client: AsyncClient, world: dict[str, Any]) -> None:
    h = await _login(wealth_client, world["compliance"])
    body = {
        "topic": "fees",
        "title": "Fees, revised",
        "label": "Draft for review",
        "body": {k: f"{k} text" for k in ("what", "why", "upside", "downside", "uncertainty")},
    }
    r = await wealth_client.post("/api/v1/wealth/education/content", json=body, headers=h)
    assert r.status_code == 201, r.text
    draft = r.json()
    assert draft["status"] == "draft" and draft["version"] == 2
    r = await wealth_client.post(
        f"/api/v1/wealth/education/content/{draft['content_id']}/approve", json={}, headers=h
    )
    assert r.status_code == 403  # author cannot approve
    h2 = await _login(wealth_client, world["compliance2"])
    r = await wealth_client.post(
        f"/api/v1/wealth/education/content/{draft['content_id']}/approve", json={}, headers=h2
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    listed = (await wealth_client.get("/api/v1/wealth/education/content")).json()
    fees = [c for c in listed if c["topic"] == "fees"]
    assert {c["status"] for c in fees} == {"approved", "retired"}
    h = await _login(wealth_client, world["rm"])
    r = await wealth_client.post("/api/v1/wealth/education/content", json=body, headers=h)
    assert r.status_code == 403
