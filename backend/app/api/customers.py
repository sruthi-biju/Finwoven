"""Customers (canonical parties): list from PostgreSQL (RLS-scoped, current state) and the graph
from the Neo4j projection (read-only, allowlisted query; the institution comes from the caller,
never from the request). Path ids are party business keys (e.g. the core-banking CIF).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel
from sqlalchemy import text

from app.auth.deps import require
from app.auth.principal import Principal
from app.core.db import current_version, tenant_transaction
from app.core.problems import Problem, problem_responses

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
    WHERE p.status <> 'merged'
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


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: str
    role: str | None = None


class CustomerGraph(BaseModel):
    customer_id: str
    synthetic: bool
    nodes: list[GraphNode]
    edges: list[GraphEdge]


@router.get(
    "",
    response_model=list[CustomerSummary],
    operation_id="listCustomers",
    responses=problem_responses(401, 403),
)
async def list_customers(request: Request, principal: CustomerReader) -> list[CustomerSummary]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (await conn.execute(text(LIST_SQL))).all()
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
    opened = n.get("opened_on")
    return GraphNode(
        id=f"{kind}:{n['key']}",
        kind=kind,
        label=(n.get("type") or kind).replace("_", " "),
        key=n["key"],
        product_type=n.get("type"),
        currency=n.get("currency"),
        opened_on=opened.to_native() if hasattr(opened, "to_native") else opened,
        status=n.get("status"),
    )


@router.get(
    "/{customer_id}/graph",
    response_model=CustomerGraph,
    operation_id="getCustomerGraph",
    responses=problem_responses(401, 403, 404, 422, 503),
)
async def customer_graph(
    customer_id: CustomerId, request: Request, principal: CustomerReader
) -> CustomerGraph:
    rows = await request.app.state.graph_reader.run(
        "party.graph",
        institution_id=str(principal.institution_id),
        party_key=customer_id,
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
        edges.append(
            GraphEdge(
                id=f"{rel}:{party['party_key']}:{node.id}",
                source=centre,
                target=node.id,
                kind=rel,
                role=entry.get("role"),
            )
        )
    return CustomerGraph(
        customer_id=party["party_key"],
        synthetic=bool(party.get("synthetic")),
        nodes=list(nodes.values()),
        edges=edges,
    )
