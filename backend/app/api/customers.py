"""Customers (canonical parties): list from PostgreSQL (RLS-scoped, current state) and the graph
from the Neo4j projection (read-only, allowlisted query; the institution comes from the caller,
never from the request). Path ids are party business keys (e.g. the core-banking CIF).

The graph can be read as of a business date (`valid_at`) and a knowledge instant (`known_at`,
handbook §5). Authorization is always today's: a historical read never widens what the caller
may see. Relationships and profile facts are historical; node attributes are current values.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, audit_access, require_party, resolve
from app.core.db import current_version, tenant_transaction
from app.core.problems import Problem, problem_responses
from app.core.temporal import AsOf

router = APIRouter(prefix="/api/v1/customers", tags=["customers"])
CustomerReader = Annotated[Principal, Depends(require("customer:read"))]
CustomerId = Annotated[str, Path(pattern=r"^[A-Za-z0-9._:-]{1,64}$")]


# Customers in scope, filtered and sorted, one page. Holdings are counted for the page only.
# `{where}` and `{order}` are chosen from fixed fragments below, never from input.
PAGE_SQL = f"""
    WITH visible AS (
        SELECT p.party_id, p.party_key, p.party_kind, p.display_name, p.segment, p.status,
               p.synthetic, cur.tier, cur.open_needs, cur.service_actions, cur.eligible,
               rm.rm_key, rm.rm_name
        FROM party p
        LEFT JOIN LATERAL (
            SELECT max(i.code) FILTER (WHERE i.kind = 'flag') AS tier,
                   count(*) FILTER (WHERE i.kind = 'need' AND i.review_status = 'open')
                       AS open_needs,
                   count(*) FILTER (WHERE i.kind = 'action'
                                    AND i.payload->>'purpose' = 'service') AS service_actions,
                   count(*) FILTER (WHERE i.kind = 'candidate'
                                    AND i.payload->>'eligibility' = 'eligible') AS eligible
            FROM decision_snapshot s JOIN insight i
              ON i.institution_id = s.institution_id AND i.snapshot_id = s.snapshot_id
            WHERE s.party_id = p.party_id AND s.status = 'current'
        ) cur ON TRUE
        LEFT JOIN LATERAL (
            SELECT r.rm_key, r.display_name AS rm_name FROM rm_assignment a
            JOIN relationship_manager r ON r.institution_id = a.institution_id
                                        AND r.rm_id = a.rm_id
            WHERE a.party_id = p.party_id AND {current_version("a")}
            LIMIT 1
        ) rm ON TRUE
        WHERE p.status <> 'merged' AND {{scope}} AND {{where}}
    ), page AS (
        SELECT v.*, count(*) OVER () AS total FROM visible v
        ORDER BY {{order}}
        LIMIT :limit OFFSET :offset
    )
    SELECT page.*,
           (SELECT count(*) FROM account_holder h
             WHERE h.party_id = ANY(ids.v) AND {current_version("h")})
         + (SELECT count(*) FROM loan l WHERE l.borrower_party_id = ANY(ids.v))
         + (SELECT count(*) FROM card c WHERE c.cardholder_party_id = ANY(ids.v))
         + (SELECT count(*) FROM insurance_policy i
             WHERE i.policyholder_party_id = ANY(ids.v) AND {current_version("i")})
         + (SELECT count(*) FROM wealth_holding w
             WHERE w.investor_party_id = ANY(ids.v) AND {current_version("w")}) AS n
    FROM page
    -- a survivor of merges counts the merged parties' holdings too (merged parties are hidden)
    CROSS JOIN LATERAL (
        SELECT array_append(array_agg(m.merged_party_id), page.party_id) AS v
        FROM party_merge m WHERE m.survivor_party_id = page.party_id AND m.system_to IS NULL
    ) ids
    ORDER BY {{order}}
"""  # noqa: S608 - constant aliases only

TIER_RANK = (
    "CASE {a}tier WHEN 'attention' THEN 0 WHEN 'watch' THEN 1 WHEN 'unknown' THEN 2"
    " WHEN 'none' THEN 3 ELSE 4 END"
)
SORTS = {
    "attention": f"{TIER_RANK.format(a='')}, service_actions DESC, party_key",
    "name": "lower(display_name), party_key",
    "customer_id": "party_key",
}
Sort = Literal["attention", "name", "customer_id"]
Tier = Literal["attention", "watch", "unknown", "none"]

# Neo4j label -> API node kind, most specific first.
NODE_KINDS = (
    ("Account", "account"),
    ("Loan", "loan"),
    ("Card", "card"),
    ("Policy", "policy"),
    ("WealthHolding", "wealth_holding"),
    ("Complaint", "complaint"),
    ("FinancialProfileFact", "profile_fact"),
    ("RelationshipManager", "relationship_manager"),
    ("Sector", "sector"),
    ("InvestorGoal", "goal"),
    ("WealthPlan", "wealth_plan"),
    ("Organization", "organization"),
    ("Person", "person"),
)


class CustomerSummary(BaseModel):
    customer_id: str
    kind: str
    display_name: str
    segment: str | None
    status: str
    product_count: int
    synthetic: bool
    attention: str | None = None  # churn attention tier of the current snapshot (not a probability)
    open_needs: int = 0
    service_actions: int = 0
    eligible_candidates: int = 0
    rm_id: str | None = None
    rm_name: str | None = None


class CustomerPage(BaseModel):
    items: list[CustomerSummary]
    total: int
    limit: int
    offset: int


class GraphNode(BaseModel):
    id: str
    kind: str
    label: str
    key: str | None = None
    product_type: str | None = None
    currency: str | None = None
    opened_on: date | None = None
    status: str | None = None
    amount_minor: int | None = None
    verification_status: str | None = None
    severity: str | None = None


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: str
    role: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    via: str | None = None  # customer id of a party merged into this one, if it came from there


class GraphFreshness(BaseModel):
    """How current the graph projection is for this customer (handbook §5: expose lag)."""

    status: Literal["current", "pending", "quarantined"] = Field(
        description="current: every change to this customer is in the graph; pending: some are "
        "still queued; quarantined: a change could not be applied and needs an operator"
    )
    last_applied_at: datetime | None = Field(
        description="Last change applied for this customer; null if the graph has it only "
        "from a full rebuild or load"
    )
    pending_events: int
    oldest_pending_seconds: float | None


class CustomerGraph(BaseModel):
    customer_id: str
    synthetic: bool
    valid_at: date
    known_at: datetime
    truncated: bool
    freshness: GraphFreshness
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class GraphPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valid_at: date | None = None
    known_at: datetime | None = None


class GraphCompareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    before: GraphPoint
    after: GraphPoint = Field(default_factory=GraphPoint)


class GraphChange(BaseModel):
    id: str
    changes: dict[str, list[Any]] = Field(description="field -> [before, after]")


class GraphPointOut(BaseModel):
    valid_at: date
    known_at: datetime


class GraphDiff(BaseModel):
    customer_id: str
    before: GraphPointOut
    after: GraphPointOut
    truncated: bool = Field(description="Either side hit the size cap; the diff may be partial")
    added_nodes: list[GraphNode]
    removed_nodes: list[GraphNode]
    changed_nodes: list[GraphChange]
    added_edges: list[GraphEdge]
    removed_edges: list[GraphEdge]
    changed_edges: list[GraphChange]


GRAPH_LIMIT = 300  # neighbours per snapshot (so at most 301 nodes and 300 edges); see `truncated`


@router.get(
    "",
    response_model=CustomerPage,
    operation_id="listCustomers",
    responses=problem_responses(401, 403, 422),
)
async def list_customers(
    request: Request,
    caller: ScopedReader,
    *,
    q: Annotated[
        str | None,
        Query(max_length=64, description="Part of the name or the start of the customer id."),
    ] = None,
    kind: Annotated[Literal["person", "organization"] | None, Query()] = None,
    attention: Annotated[Tier | None, Query(description="Current attention tier.")] = None,
    has_service_actions: Annotated[bool | None, Query()] = None,
    sort: Annotated[Sort, Query()] = "attention",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> CustomerPage:
    """Customers the caller may see (today's scope), one page at a time."""
    where, params = _filters(q, kind, attention, has_service_actions)
    params |= {"limit": limit, "offset": offset}
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        pred, scope_params = scope.predicate("p.party_id")
        sql = (
            PAGE_SQL.replace("{scope}", pred)
            .replace("{where}", " AND ".join(where))
            .replace("{order}", SORTS[sort])
        )
        rows = (await conn.execute(text(sql), params | scope_params)).all()
        total = rows[0].total if rows else await _count(conn, pred, where, params | scope_params)
    return CustomerPage(
        items=[
            CustomerSummary(
                customer_id=r.party_key,
                kind=r.party_kind,
                display_name=r.display_name,
                segment=r.segment,
                status=r.status,
                product_count=r.n,
                synthetic=r.synthetic,
                attention=r.tier,
                open_needs=r.open_needs or 0,
                service_actions=r.service_actions or 0,
                eligible_candidates=r.eligible or 0,
                rm_id=r.rm_key,
                rm_name=r.rm_name,
            )
            for r in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


def _filters(
    q: str | None, kind: str | None, attention: str | None, has_service_actions: bool | None
) -> tuple[list[str], dict[str, Any]]:
    """WHERE fragments (fixed text) and their parameters for the list filters."""
    where = ["TRUE"]
    params: dict[str, Any] = {}
    if q:
        where.append(
            "(p.display_name ILIKE :q_like ESCAPE '\\' OR p.party_key ILIKE :q_prefix ESCAPE '\\')"
        )
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params |= {"q_like": f"%{escaped}%", "q_prefix": f"{escaped}%"}
    if kind:
        where.append("p.party_kind = :kind")
        params["kind"] = kind
    if attention:
        where.append("cur.tier = :tier")
        params["tier"] = attention
    if has_service_actions is not None:
        where.append("(cur.service_actions > 0) = :has_service")
        params["has_service"] = has_service_actions
    return where, params


EXPORT_MAX_ROWS = 5_000
EXPORT_COLUMNS = (
    "customer_id",
    "name",
    "kind",
    "segment",
    "status",
    "products",
    "attention_tier",
    "open_needs",
    "service_actions",
    "rm_id",
    "rm_name",
)
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: Any) -> str:
    """Text for one CSV cell. A leading formula character is neutralised with a quote so a
    spreadsheet never evaluates exported data (CSV injection)."""
    text_value = "" if value is None else str(value)
    if text_value.startswith(_FORMULA_START):
        return "'" + text_value
    return text_value


@router.get(
    "/export.csv",
    operation_id="exportCustomers",
    responses={
        200: {"content": {"text/csv": {}}, "description": "The caller's customers as CSV"},
        **problem_responses(401, 403, 422),
    },
    response_class=Response,
)
async def export_customers(
    request: Request,
    caller: ScopedReader,
    *,
    q: Annotated[str | None, Query(max_length=64)] = None,
    kind: Annotated[Literal["person", "organization"] | None, Query()] = None,
    attention: Annotated[Tier | None, Query()] = None,
    has_service_actions: Annotated[bool | None, Query()] = None,
    sort: Annotated[Sort, Query()] = "attention",
) -> Response:
    """Plan choice C4: a relationship manager or branch manager exports their own customer list
    (today's scope, the same filters as the list), at most 5,000 rows, audited. Compliance,
    admin and machine clients cannot export."""
    principal = caller.principal
    if principal.kind != "user" or principal.role not in ("rm", "manager"):
        raise Problem(403, "Only relationship managers and branch managers export their list.")
    where, params = _filters(q, kind, attention, has_service_actions)
    params |= {"limit": EXPORT_MAX_ROWS + 1, "offset": 0}
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        pred, scope_params = scope.predicate("p.party_id")
        sql = (
            PAGE_SQL.replace("{scope}", pred)
            .replace("{where}", " AND ".join(where))
            .replace("{order}", SORTS[sort])
        )
        rows = (await conn.execute(text(sql), params | scope_params)).all()
        truncated = len(rows) > EXPORT_MAX_ROWS
        rows = rows[:EXPORT_MAX_ROWS]
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type=principal.kind,
            actor_id=principal.subject,
            action="customer.export",
            outcome="success",
            details={
                "rows": len(rows),
                "truncated": truncated,
                "scope": scope.kind,
                "filters": {
                    "query": bool(q),
                    "kind": kind,
                    "attention": attention,
                    "has_service_actions": has_service_actions,
                },
            },
        )
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(EXPORT_COLUMNS)
    for r in rows:
        writer.writerow(
            _csv_cell(v)
            for v in (
                r.party_key,
                r.display_name,
                r.party_kind,
                r.segment,
                r.status,
                r.n,
                r.tier,
                r.open_needs or 0,
                r.service_actions or 0,
                r.rm_key,
                r.rm_name,
            )
        )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return Response(
        content=out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="finwoven-customers-{stamp}.csv"',
            "Cache-Control": "no-store",
            "X-Finwoven-Export-Truncated": "true" if truncated else "false",
        },
    )


async def _count(conn: Any, pred: str, where: list[str], params: dict[str, Any]) -> int:
    """Total when the page is past the end (no rows to carry the window count)."""
    sql = PAGE_SQL.split("), page AS (", maxsplit=1)[0].replace(
        "WITH visible AS (", "SELECT count(*) FROM (", 1
    )
    sql = sql.replace("{scope}", pred).replace("{where}", " AND ".join(where)) + ") v"
    return int((await conn.execute(text(sql), params)).scalar_one())


def _native(value: Any) -> Any:
    return value.to_native() if hasattr(value, "to_native") else value


def _neighbour_node(entry: dict[str, Any]) -> GraphNode:
    labels = set(entry["labels"])
    kind = next((k for label, k in NODE_KINDS if label in labels), "other")
    n = entry["node"]
    if kind in ("organization", "person"):
        return GraphNode(
            id=f"party:{n['party_key']}", kind=kind, label=n["display_name"], key=n["party_key"]
        )
    if kind in ("relationship_manager", "sector"):
        prefix = "rm" if kind == "relationship_manager" else "sector"
        return GraphNode(
            id=f"{prefix}:{n['key']}", kind=kind, label=n["display_name"], key=n["key"]
        )
    if kind == "goal":
        return GraphNode(
            id=f"goal:{n['key']}",
            kind=kind,
            label=n.get("label") or "goal",
            key=n["key"],
            currency=n.get("currency"),
            amount_minor=n.get("amount_minor"),
            status=n.get("status"),
        )
    if kind == "wealth_plan":
        return GraphNode(
            id=f"wealth_plan:{n['key']}",
            kind=kind,
            label=f"plan for {n.get('goal_key')}",
            key=n["key"],
            status=n.get("status"),
        )
    if kind == "profile_fact":
        return GraphNode(
            id=f"profile_fact:{n['key']}",
            kind=kind,
            label=(n.get("type") or kind).replace("_", " "),
            key=n["key"],
            currency=n.get("currency"),
            amount_minor=n.get("amount_minor"),
            verification_status=n.get("verification_status"),
        )
    opened = n.get("opened_on")
    return GraphNode(
        id=f"{kind}:{n['key']}",
        kind=kind,
        label=(n.get("type") or kind).replace("_", " "),
        key=n["key"],
        product_type=n.get("type"),
        currency=n.get("currency"),
        opened_on=_native(opened),
        status=n.get("status"),
        severity=n.get("severity"),
    )


_FRESHNESS_SQL = """
    WITH ids AS (
        SELECT CAST(:party_id AS uuid) AS id
        UNION ALL
        SELECT m.merged_party_id FROM party_merge m
        WHERE m.survivor_party_id = CAST(:party_id AS uuid) AND m.system_to IS NULL
    )
    SELECT max(e.processed_at) AS last_applied_at,
           count(*) FILTER (WHERE e.processed_at IS NULL AND e.quarantined_at IS NULL) AS pending,
           max(e.quarantined_at) AS last_quarantined_at,
           extract(epoch FROM now() - min(e.created_at)
               FILTER (WHERE e.processed_at IS NULL AND e.quarantined_at IS NULL)) AS oldest
    FROM outbox_event e
    WHERE e.aggregate_type = 'party' AND e.aggregate_id IN (SELECT id::text FROM ids)
"""


async def graph_freshness(conn: Any, party_id: str) -> GraphFreshness:
    row = (await conn.execute(text(_FRESHNESS_SQL), {"party_id": party_id})).one()
    status: Literal["current", "pending", "quarantined"] = "current"
    # A quarantined change matters until a later change for the customer is applied.
    if row.last_quarantined_at is not None and (
        row.last_applied_at is None or row.last_quarantined_at > row.last_applied_at
    ):
        status = "quarantined"
    elif row.pending:
        status = "pending"
    return GraphFreshness(
        status=status,
        last_applied_at=row.last_applied_at,
        pending_events=int(row.pending),
        oldest_pending_seconds=None if row.oldest is None else round(float(row.oldest), 3),
    )


async def read_graph(
    graph_reader: Any,
    principal: Principal,
    customer_id: str,
    point: AsOf,
    freshness: GraphFreshness,
) -> CustomerGraph:
    """One snapshot of the customer's neighbourhood from the read-only graph session."""
    rows = await graph_reader.run(
        "party.graph",
        institution_id=str(principal.institution_id),
        party_key=customer_id,
        limit=GRAPH_LIMIT,
        **point.params(),
    )
    if not rows or rows[0].get("party") is None:
        raise Problem(404, "Customer not found in the graph (it may not be projected yet).")
    party = rows[0]["party"]
    centre = f"customer:{party['party_key']}"
    nodes = {
        centre: GraphNode(
            id=centre,
            kind="customer",
            label=party["display_name"],
            key=party["party_key"],
            status=party.get("status"),
        )
    }
    edges: list[GraphEdge] = []
    for entry in rows[0]["neighbours"]:
        node = _neighbour_node(entry)
        nodes.setdefault(node.id, node)
        rel = entry["rel"].lower()
        via = entry.get("via")
        edges.append(
            GraphEdge(
                id=f"{rel}:{via or party['party_key']}:{node.id}",
                source=centre,
                target=node.id,
                kind=rel,
                role=entry.get("role"),
                valid_from=_native(entry.get("valid_from")),
                valid_to=_native(entry.get("valid_to")),
                via=via,
            )
        )
    return CustomerGraph(
        customer_id=party["party_key"],
        synthetic=bool(party.get("synthetic")),
        valid_at=point.valid_at,
        known_at=point.known_at,
        truncated=rows[0]["total"] > len(rows[0]["neighbours"]),
        freshness=freshness,
        nodes=list(nodes.values()),
        edges=edges,
    )


def resolve_point(valid_at: date | None, known_at: datetime | None) -> AsOf:
    try:
        return AsOf.resolve(valid_at, known_at, now=datetime.now(UTC))
    except ValueError as exc:
        raise Problem(422, str(exc)) from None


@router.get(
    "/{customer_id}/graph",
    response_model=CustomerGraph,
    operation_id="getCustomerGraph",
    responses=problem_responses(401, 403, 404, 422, 503),
)
async def customer_graph(
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    valid_at: Annotated[
        date | None, Query(description="Business date (default: today, UTC).")
    ] = None,
    known_at: Annotated[
        datetime | None,
        Query(description="Knowledge instant with UTC offset, not in the future (default: now)."),
    ] = None,
) -> CustomerGraph:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        # Out of scope or unknown first (404), whatever time is asked; then the time checks.
        scope = await resolve(conn, principal, caller.purpose)
        party_id = await require_party(conn, scope, customer_id)
        point = resolve_point(valid_at, known_at)
        await audit_access(
            conn, scope, customer_id=customer_id, view="graph", historical=known_at is not None
        )
        freshness = await graph_freshness(conn, party_id)
    return await read_graph(
        request.app.state.graph_reader, principal, customer_id, point, freshness
    )


def _diff_fields(before: BaseModel, after: BaseModel) -> dict[str, list[Any]]:
    a, b = before.model_dump(mode="json"), after.model_dump(mode="json")
    return {k: [a[k], b[k]] for k in a if a[k] != b[k]}


@router.post(
    "/{customer_id}/graph/compare",
    response_model=GraphDiff,
    operation_id="compareCustomerGraph",
    responses=problem_responses(400, 401, 403, 404, 422, 503),
)
async def compare_customer_graph(
    customer_id: CustomerId,
    body: GraphCompareIn,
    request: Request,
    caller: ScopedReader,
) -> GraphDiff:
    """What changed in the customer's graph between two (business date, knowledge instant)
    points: nodes and relationships added, removed or changed. Read-only; audited as a
    historical read. Node attributes are current values, so a node "changes" only through its
    relationships and profile facts."""
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        party_id = await require_party(conn, scope, customer_id)
        before_point = resolve_point(body.before.valid_at, body.before.known_at)
        after_point = resolve_point(body.after.valid_at, body.after.known_at)
        await audit_access(conn, scope, customer_id=customer_id, view="graph", historical=True)
        freshness = await graph_freshness(conn, party_id)
    reader = request.app.state.graph_reader
    before = await read_graph(reader, principal, customer_id, before_point, freshness)
    after = await read_graph(reader, principal, customer_id, after_point, freshness)
    return diff_graphs(before, after)


def diff_graphs(before: CustomerGraph, after: CustomerGraph) -> GraphDiff:
    """Nodes and relationships added, removed or changed between two snapshots (by id)."""
    bn, an = {n.id: n for n in before.nodes}, {n.id: n for n in after.nodes}
    be, ae = {e.id: e for e in before.edges}, {e.id: e for e in after.edges}
    return GraphDiff(
        customer_id=after.customer_id,
        before=GraphPointOut(valid_at=before.valid_at, known_at=before.known_at),
        after=GraphPointOut(valid_at=after.valid_at, known_at=after.known_at),
        truncated=before.truncated or after.truncated,
        added_nodes=[n for i, n in an.items() if i not in bn],
        removed_nodes=[n for i, n in bn.items() if i not in an],
        changed_nodes=[
            GraphChange(id=i, changes=c)
            for i, n in an.items()
            if i in bn and (c := _diff_fields(bn[i], n))
        ],
        added_edges=[e for i, e in ae.items() if i not in be],
        removed_edges=[e for i, e in be.items() if i not in ae],
        changed_edges=[
            GraphChange(id=i, changes=c)
            for i, e in ae.items()
            if i in be and (c := _diff_fields(be[i], e))
        ],
    )
