"""Sector research (Phase 5B, WEALTH-02, handbook §18.12 "Market"): the pipeline rejects what it
must, corrections reproduce the earlier dossier at an earlier knowledge time, a proposed policy is
never in force, material events wait for a compliance review, small sentiment samples are
suppressed, stale figures are flagged, and sentiment has no link to any customer."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from app.market_intelligence.loader import load
from finwoven_sim.research import feed

pytestmark = pytest.mark.integration
TODAY = datetime.now(UTC).date()


@pytest.fixture
def research(settings: Settings, make_institution: Callable[[str], uuid.UUID]) -> dict[str, Any]:
    inst = make_institution("research")
    catalog, deliveries = feed(TODAY, 42)
    results = []
    marks = []
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        for delivery in deliveries:
            results.append(load(conn, inst, delivery, catalog))
            marks.append(datetime.now(UTC))
        again = load(conn, inst, deliveries[0], catalog)  # a whole redelivery
    return {"inst": inst, "results": results, "marks": marks, "again": again}


async def _login(client: AsyncClient, user: dict[str, object]) -> dict[str, str]:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return {"x-csrf-token": str(r.json()["csrf_token"])}


def test_pipeline_rejects_and_dedups(research: dict[str, Any]) -> None:
    first, later = research["results"]
    reasons = first.reasons
    assert first.duplicates == 1
    for reason in (
        "unregistered source",
        "unverified source",
        "excerpt not permitted by the source's rights",
        "conflicting redelivery",
        "invalid metric",
        "unmapped sector space-tourism",
    ):
        assert any(r.startswith(reason) for r in reasons), (reason, reasons)
    assert later.accepted == 2 and later.rejected == 0
    # Redelivering everything changes nothing: duplicates or the same rejections.
    assert research["again"].accepted == 0
    assert research["again"].duplicates >= first.accepted


async def test_dossier_replay_policy_review_sentiment(
    wealth_client: AsyncClient,
    app_client: AsyncClient,
    research: dict[str, Any],
    make_user: Callable[..., dict[str, object]],
) -> None:
    inst = research["inst"]
    before_corrections = research["marks"][0]
    rm = make_user(inst, "rm")
    await _login(wealth_client, rm)

    sectors = (await wealth_client.get("/api/v1/sectors")).json()
    keys = {s["sector_key"] for s in sectors}
    assert {"ai-semis", "ai-semis.chips", "renewables", "robotics"} <= keys
    assert all(s["synthetic"] for s in sectors)

    now = (await wealth_client.get("/api/v1/sectors/ai-semis/dossier")).json()
    hist = now["historical"]
    assert hist["status"] == "ok"
    series = hist["series"][0]
    assert series["growth"]["value_bps"] is not None
    assert "not an investor return" in series["growth"]["label"]
    old = (
        await wealth_client.get(
            "/api/v1/sectors/ai-semis/dossier",
            params={"known_at": before_corrections.isoformat()},
        )
    ).json()
    latest_now = now["historical"]["series"][0]["points"][-1]
    latest_then = old["historical"]["series"][0]["points"][-1]
    assert latest_now["period_end"] == latest_then["period_end"]
    assert latest_now["value"] != latest_then["value"]  # the correction, and what came before
    assert now["forecasts"]["items"] and now["assumptions"]["items"]
    assert all(i["kind"] == "forecast" for i in now["forecasts"]["items"])
    assert all(i["assumptions"] for i in now["forecasts"]["items"])

    # Forecast revision: the earlier issue is what was known before it.
    ren = (await wealth_client.get("/api/v1/sectors/renewables/dossier")).json()
    ren_old = (
        await wealth_client.get(
            "/api/v1/sectors/renewables/dossier",
            params={"known_at": before_corrections.isoformat()},
        )
    ).json()
    assert ren["forecasts"]["items"][0]["value"] != ren_old["forecasts"]["items"][0]["value"]

    # Enacted with a future effective date: not in force today, in force after it.
    policy = next(e for e in ren["events"]["items"] if e["event_key"] == "renewables-policy-1")
    assert policy["stage"] == "enacted" and policy["in_force"] is False
    assert [s["stage"] for s in policy["stages"]] == ["proposed", "enacted"]
    assert policy["review"] == "awaiting_review" and policy["usable"] is False
    later = date.fromisoformat(policy["effective_on"]) + timedelta(days=1)
    future = (
        await wealth_client.get(
            "/api/v1/sectors/renewables/dossier", params={"valid_at": later.isoformat()}
        )
    ).json()
    assert next(e for e in future["events"]["items"] if e["event_key"] == "renewables-policy-1")[
        "in_force"
    ]
    # Before enactment the proposal is shown as proposed, never as in force.
    mid = date.fromisoformat(policy["stages"][0]["published_at"][:10]) + timedelta(days=1)
    early = (
        await wealth_client.get(
            "/api/v1/sectors/renewables/dossier", params={"valid_at": mid.isoformat()}
        )
    ).json()
    proposed = next(e for e in early["events"]["items"] if e["event_key"] == "renewables-policy-1")
    assert proposed["stage"] == "proposed" and proposed["in_force"] is False

    # Withdrawn proposal: shown, not usable.
    storage = (await wealth_client.get("/api/v1/sectors/storage/dossier")).json()
    withdrawn = next(e for e in storage["events"]["items"] if e["event_key"] == "storage-policy-1")
    assert withdrawn["stage"] == "withdrawn" and withdrawn["usable"] is False

    # Sentiment: suppressed under the minimum sample; otherwise an index with its sample.
    cyber = (await wealth_client.get("/api/v1/sectors/cyber/dossier")).json()
    assert cyber["sentiment"]["status"] == "suppressed" and cyber["sentiment"]["index_bps"] is None
    assert ren["sentiment"]["index_bps"] is not None
    assert ren["sentiment"]["classified"] >= ren["sentiment"]["minimum_sample"]
    # Stale figures are flagged, not hidden.
    robotics = (await wealth_client.get("/api/v1/sectors/robotics/dossier")).json()
    assert robotics["historical"]["status"] == "stale"
    assert "historical_stale" in robotics["flags"]

    # Review: RMs cannot; compliance reviews once; the decision is part of later dossiers.
    assert (await wealth_client.get("/api/v1/research/review")).status_code == 403
    compliance = make_user(inst, "compliance")
    h = await _login(wealth_client, compliance)
    queue = (await wealth_client.get("/api/v1/research/review")).json()
    # Only the latest stage of each event is queued; an earlier stage is history.
    assert len({q["event_key"] for q in queue}) == len(queue)
    item = next(q for q in queue if q["event_key"] == "renewables-policy-1")
    assert item["stage"] == "enacted"
    earlier = f"/api/v1/research/events/{proposed['version_id']}/review"
    r = await wealth_client.post(earlier, json={"decision": "approved"}, headers=h)
    assert r.status_code == 409, r.text
    url = f"/api/v1/research/events/{item['version_id']}/review"
    r = await wealth_client.post(url, json={"decision": "approved", "note": "ok"}, headers=h)
    assert r.status_code == 201, r.text
    assert (
        await wealth_client.post(url, json={"decision": "rejected"}, headers=h)
    ).status_code == 409
    ren = (await wealth_client.get("/api/v1/sectors/renewables/dossier")).json()
    policy = next(e for e in ren["events"]["items"] if e["event_key"] == "renewables-policy-1")
    assert policy["review"] == "approved" and policy["usable"] is True
    sources = (await wealth_client.get("/api/v1/research/sources")).json()
    unverified = next(s for s in sources if s["source_key"] == "syn-unverified-blog")
    assert unverified["verified_at"] is None and unverified["rejected"] >= 1

    # Unknown sector 404; flag off 404.
    assert (await wealth_client.get("/api/v1/sectors/nope/dossier")).status_code == 404
    await _login(app_client, rm)
    assert (await app_client.get("/api/v1/sectors")).status_code == 404


def test_sentiment_has_no_customer_link(migrator: psycopg.Connection) -> None:
    cols = {
        r[0]
        for r in migrator.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
            ("sentiment_window",),
        ).fetchall()
    }
    assert not cols & {"party_id", "customer_id", "account_id", "user_id", "person_id"}
    fks = migrator.execute(
        "SELECT confrelid::regclass::text FROM pg_constraint WHERE conrelid ="
        " 'sentiment_window'::regclass AND contype = 'f'"
    ).fetchall()
    assert {f[0] for f in fks} <= {"institution", "sector", "research_record"}
