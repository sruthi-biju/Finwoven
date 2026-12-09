"""Run the core engines for one party and store the result as a decision snapshot with evidence
(Phase 3 S7, handbook §8: "Record evidence, observation window, calculation and uncertainty").

Called by the worker (worker.insights) in the worker role and RLS scope. `replay` recomputes a
stored snapshot at its own cutoff with the rule versions it recorded, so a past decision can be
reproduced and checked (CORE-05).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.temporal import AsOf
from app.intelligence import engines as e
from app.intelligence import rules as r
from app.intelligence.features import FeatureSet, compute_features


@dataclass(frozen=True)
class Outputs:
    features: FeatureSet
    opportunity: e.OpportunityResult | None
    churn: e.ChurnResult | None
    needs: tuple[e.Need, ...] | None
    actions: e.ActionResult | None


async def compute(
    conn: AsyncConnection, party_id: uuid.UUID, point: AsOf, active: r.ActiveRules
) -> Outputs:
    """Engines without an approved rule set do not run (their output is None). Feature windows
    use the approved rules where present and the seed defaults otherwise."""
    rules: dict[str, r.Rules] = {
        name: active.rules.get(name) or r.RULE_MODELS[name]() for name in r.ENGINES
    }
    fs = await compute_features(conn, party_id, point, r.feature_params(rules))
    opp_rules = active.rules.get("opportunity")
    churn_rules = active.rules.get("churn")
    needs_rules = active.rules.get("needs")
    nba_rules = active.rules.get("next_best_action")
    opp = e.opportunity(fs, opp_rules) if isinstance(opp_rules, r.OpportunityRules) else None
    risk = e.churn(fs, churn_rules) if isinstance(churn_rules, r.ChurnRules) else None
    found = e.needs(fs, needs_rules) if isinstance(needs_rules, r.NeedsRules) else None
    actions = None
    if (
        isinstance(nba_rules, r.NextBestActionRules)
        and opp is not None
        and risk is not None
        and found is not None
    ):
        actions = e.next_best_action(fs, opp, risk, found, nba_rules)
    return Outputs(fs, opp, risk, found, actions)


@dataclass(frozen=True)
class _Row:
    engine: str
    kind: str
    code: str
    payload: dict[str, Any]
    evidence: tuple[str, ...]


def _rows(out: Outputs) -> list[_Row]:
    rows: list[_Row] = []
    if out.opportunity is not None:
        for c in out.opportunity.candidates:
            refs = tuple(x for reason in (*c.reasons, *c.blocks) for x in reason.evidence)
            rows.append(_Row("opportunity", "candidate", c.family, e.to_json(c), refs))
    if out.churn is not None:
        refs = tuple(x for reason in out.churn.signals for x in reason.evidence)
        rows.append(_Row("churn", "flag", out.churn.tier, e.to_json(out.churn), refs))
    for need in out.needs or ():
        rows.append(_Row("needs", "need", need.topic, e.to_json(need), need.reason.evidence))
    if out.actions is not None:
        for action in out.actions.actions:
            refs = tuple(x for reason in action.reasons for x in reason.evidence)
            rows.append(_Row("next_best_action", "action", action.kind, e.to_json(action), refs))
    return rows


def comparable(out: Outputs) -> list[tuple[str, str, str, str]]:
    """What a replay must reproduce exactly: every insight's engine, kind, code and payload."""
    return [(x.engine, x.kind, x.code, json.dumps(x.payload, sort_keys=True)) for x in _rows(out)]


async def store(
    conn: AsyncConnection,
    *,
    institution_id: uuid.UUID,
    party_id: uuid.UUID,
    point: AsOf,
    active: r.ActiveRules,
    out: Outputs,
    trigger: str,
) -> int:
    """Supersede the party's current snapshot and insert the new one with its insights."""
    await conn.execute(
        text(
            "UPDATE decision_snapshot SET status = 'superseded', superseded_at = clock_timestamp(),"
            " supersede_reason = :reason WHERE party_id = :party AND status = 'current'"
        ),
        {"party": party_id, "reason": trigger},
    )
    snapshot_id: int = (
        await conn.execute(
            text(
                "INSERT INTO decision_snapshot (institution_id, party_id, valid_at, known_at,"
                " trigger, rule_set_ids, missing_engines, features) VALUES (:inst, :party,"
                " :valid_at, :known_at, :trigger, CAST(:rules AS jsonb), :missing,"
                " CAST(:features AS jsonb)) RETURNING snapshot_id"
            ),
            {
                "inst": institution_id,
                "party": party_id,
                **point.params(),
                "trigger": trigger,
                "rules": json.dumps(active.rule_set_ids),
                "missing": active.missing,
                "features": json.dumps(out.features.as_json()),
            },
        )
    ).scalar_one()
    for rank, row in enumerate(_rows(out)):
        insight_id = (
            await conn.execute(
                text(
                    "INSERT INTO insight (institution_id, snapshot_id, party_id, engine, kind,"
                    " code, rank, payload, review_status) VALUES (:inst, :snap, :party, :engine,"
                    " :kind, :code, :rank, CAST(:payload AS jsonb), :review) RETURNING insight_id"
                ),
                {
                    "inst": institution_id,
                    "snap": snapshot_id,
                    "party": party_id,
                    "engine": row.engine,
                    "kind": row.kind,
                    "code": row.code,
                    "rank": rank,
                    "payload": json.dumps(row.payload),
                    "review": "open" if row.kind == "need" else None,
                },
            )
        ).scalar_one()
        for ref in sorted(set(row.evidence)):
            await conn.execute(
                text(
                    "INSERT INTO insight_evidence (institution_id, insight_id, ref)"
                    " VALUES (:inst, :id, :ref)"
                ),
                {"inst": institution_id, "id": insight_id, "ref": ref},
            )
    return snapshot_id


async def replay(conn: AsyncConnection, snapshot_id: int) -> tuple[Outputs, list[Any]]:
    """Recompute a stored snapshot at its own cutoff with the rule versions it recorded.
    Returns the new outputs and the stored insights in the `comparable` shape."""
    snap = (
        await conn.execute(
            text(
                "SELECT party_id, valid_at, known_at, rule_set_ids FROM decision_snapshot"
                " WHERE snapshot_id = :id"
            ),
            {"id": snapshot_id},
        )
    ).one()
    ids = dict(snap.rule_set_ids)
    rows = (
        await conn.execute(
            text(
                "SELECT rule_set_id, engine, version, thresholds FROM rule_set"
                " WHERE rule_set_id = ANY(:ids)"
            ),
            {"ids": list(ids.values())},
        )
    ).all()
    active = r.ActiveRules(
        {x.engine: r.validate_thresholds(x.engine, x.thresholds) for x in rows},
        {x.engine: x.rule_set_id for x in rows},
        {x.engine: x.version for x in rows},
    )
    point = AsOf(snap.valid_at, snap.known_at)
    out = await compute(conn, snap.party_id, point, active)
    stored = (
        await conn.execute(
            text(
                "SELECT engine, kind, code, payload FROM insight WHERE snapshot_id = :id"
                " ORDER BY rank"
            ),
            {"id": snapshot_id},
        )
    ).all()
    return out, [(s.engine, s.kind, s.code, json.dumps(s.payload, sort_keys=True)) for s in stored]
