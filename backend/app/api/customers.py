"""Synthetic customers (phase 0): list from PostgreSQL (RLS-scoped) and the graph from Neo4j
(read-only, allowlisted query, institution taken from the caller, never from the request)."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel
from sqlalchemy import text

from app.auth.deps import require
from app.auth.principal import Principal
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses

router = APIRouter(prefix="/api/v1/customers", tags=["customers"])
CustomerReader = Annotated[Principal, Depends(require("customer:read"))]
CustomerId = Annotated[str, Path(pattern=r"^[A-Za-z0-9._:-]{1,64}$")]


class CustomerSummary(BaseModel):
    customer_id: str
    display_name: str
    segment: str
    product_count: int
    synthetic: bool


class GraphNode(BaseModel):
    id: str
    kind: str
    label: str
    product_type: str | None = None
    currency: str | None = None
    opened_on: date | None = None
    status: str | None = None


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: str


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
        rows = (
            await conn.execute(
                text(
                    "SELECT customer_id, display_name, segment, jsonb_array_length(products) AS n, "
                    "synthetic FROM synthetic_customer ORDER BY customer_id LIMIT 200"
                )
            )
        ).all()
    return [
        CustomerSummary(
            customer_id=r.customer_id,
            display_name=r.display_name,
            segment=r.segment,
            product_count=r.n,
            synthetic=r.synthetic,
        )
        for r in rows
    ]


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
        "customer.graph",
        institution_id=str(principal.institution_id),
        customer_id=customer_id,
    )
    if not rows or rows[0].get("customer") is None:
        raise Problem(404, "Customer not found in the graph (it may not be projected yet).")
    customer = rows[0]["customer"]
    nodes = [
        GraphNode(
            id=f"customer:{customer['customer_id']}",
            kind="customer",
            label=customer["display_name"],
        )
    ]
    edges = []
    for p in sorted(rows[0]["products"], key=lambda p: p["product_id"]):
        opened = p.get("opened_on")
        nodes.append(
            GraphNode(
                id=f"product:{p['product_id']}",
                kind="product",
                label=p["product_type"].replace("_", " "),
                product_type=p["product_type"],
                currency=p["currency"],
                opened_on=opened.to_native() if hasattr(opened, "to_native") else opened,
                status=p["status"],
            )
        )
        edges.append(
            GraphEdge(
                id=f"holds:{customer['customer_id']}:{p['product_id']}",
                source=f"customer:{customer['customer_id']}",
                target=f"product:{p['product_id']}",
                kind="holds",
            )
        )
    return CustomerGraph(
        customer_id=customer["customer_id"],
        synthetic=bool(customer.get("synthetic")),
        nodes=nodes,
        edges=edges,
    )
