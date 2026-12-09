"""Customers (canonical parties): list from PostgreSQL (RLS-scoped, current state) and the graph
from the Neo4j projection (read-only, allowlisted query; the institution comes from the caller,
never from the request). Path ids are party business keys (e.g. the core-banking CIF).

The graph can be read as of a business date (`valid_at`) and a knowledge instant (`known_at`,
handbook §5). Authorization is always today's: a historical read never widens what the caller
may see. Relationships and profile facts are historical; node attributes are current values.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel
from sqlalchemy import text

from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, audit_access, require_party, resolve
from app.core.db import current_version, tenant_transaction
from app.core.problems import Problem, problem_responses
from app.core.temporal import AsOf

router = APIRouter(prefix="/api/v1/customers", tags=["customers"])
CustomerReader = Annotated[Principal, Depends(require("customer:read"))]
CustomerId = Annotated[str, Path(pattern=r"^[A-Za-z0-9._:-]{1,64}$")]


LIST_SQL = f"""
    SELECT p.party_key, p.party_kind, p.display_name, p.segment, p.status, p.synthetic,
           (SELECT count(*) FROM account_holder h
             WHERE h.party_id = ANY(ids.v) AND {current_version("h")})
         + (SELECT count(*) FROM loan l WHERE l.borrower_party_id = ANY(ids.v))
         + (SELECT count(*) FROM card c WHERE c.cardholder_party_id = ANY(ids.v))
         + (SELECT count(*) FROM insurance_policy i
             WHERE i.policyholder_party_id = ANY(ids.v) AND {current_version("i")})
         + (SELECT count(*) FROM wealth_holding w
             WHERE w.investor_party_id = ANY(ids.v) AND {current_version("w")}) AS n
    FROM party p
    -- a survivor of merges counts the merged parties' holdings too (merged parties are hidden)
    CROSS JOIN LATERAL (
        SELECT array_append(array_agg(m.merged_party_id), p.party_id) AS v
        FROM party_merge m WHERE m.survivor_party_id = p.party_id AND m.system_to IS NULL
    ) ids
    WHERE p.status <> 'merged' AND {{scope}}
    ORDER BY p.party_kind DESC, p.party_key
    LIMIT 200
"""  # noqa: S608 - constant aliases only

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


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: str
    role: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    via: str | None = None  # customer id of a party merged into this one, if it came from there


class CustomerGraph(BaseModel):
    customer_id: str
    synthetic: bool
    valid_at: date
    known_at: datetime
    truncated: bool
    nodes: list[GraphNode]
    edges: list[GraphEdge]


GRAPH_LIMIT = 300  # neighbours per snapshot; `truncated` says when more exist


@router.get(
    "",
    response_model=list[CustomerSummary],
    operation_id="listCustomers",
    responses=problem_responses(401, 403),
)
async def list_customers(request: Request, caller: ScopedReader) -> list[CustomerSummary]:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        pred, params = scope.predicate("p.party_id")
        rows = (await conn.execute(text(LIST_SQL.replace("{scope}", pred)), params)).all()
    return [
        CustomerSummary(
            customer_id=r.party_key,
            kind=r.party_kind,
            display_name=r.display_name,
            segment=r.segment,
            status=r.status,
            product_count=r.n,
            synthetic=r.synthetic,
        )
        for r in rows
    ]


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
    if kind == "relationship_manager":
        return GraphNode(id=f"rm:{n['key']}", kind=kind, label=n["display_name"], key=n["key"])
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
    )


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
        await require_party(conn, scope, customer_id)
        try:
            point = AsOf.resolve(valid_at, known_at, now=datetime.now(UTC))
        except ValueError as exc:
            raise Problem(422, str(exc)) from None
        await audit_access(
            conn, scope, customer_id=customer_id, view="graph", historical=known_at is not None
        )
    rows = await request.app.state.graph_reader.run(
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
        nodes=list(nodes.values()),
        edges=edges,
    )
