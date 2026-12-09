"""Which customers a caller may see, and why (Phase 4 S1, GOV-01; handbook §10, §12).

One policy, used by every customer read (SQL lists, Customer 360, graph, insights, evidence,
tools, exports, live updates and history):

- RM: customers currently assigned to the RM record linked to the user (app_user.rm_key).
- Manager: customers currently assigned to any RM of the manager's branch (app_user.branch_code).
- Compliance: every customer of the institution, only with a stated purpose (header
  `X-Finwoven-Purpose`), and every such read is audited.
- Machine clients: the institution, for the scopes their token carries (ADR-013).
- Anyone else, or a user with no link: nothing (deny by default).

"Currently" means today's assignment, also for historical reads: looking at the past never widens
what a caller may see now (handbook §5). Institution isolation stays with RLS (ADR-017); this adds
the customer level on top.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from fastapi import Depends, Header
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.core.problems import Problem

PURPOSE_HEADER: Final = "X-Finwoven-Purpose"
Purpose = Literal[
    "relationship_service",
    "complaint_review",
    "identity_review",
    "audit_review",
    "machine_tool",
    "adviser_review",
]
COMPLIANCE_PURPOSES: Final[frozenset[str]] = frozenset(
    {"complaint_review", "identity_review", "audit_review"}
)

# Parties assigned today (valid now, current knowledge) to an RM matching the condition.
_ASSIGNED = """
    SELECT a.party_id FROM rm_assignment a
    JOIN relationship_manager r ON r.institution_id = a.institution_id AND r.rm_id = a.rm_id
    WHERE {cond} AND a.system_to IS NULL
      AND a.valid_from <= CURRENT_DATE AND (a.valid_to IS NULL OR a.valid_to > CURRENT_DATE)
"""
# A survivor of merges is visible when it, or a party merged into it, is assigned.
_VISIBLE = """
    {col} IN (
        SELECT x.party_id FROM ({assigned}) x
        UNION
        SELECT m.survivor_party_id FROM party_merge m
        WHERE m.system_to IS NULL AND m.merged_party_id IN ({assigned})
    )
"""


@dataclass(frozen=True)
class CustomerScope:
    kind: Literal["rm", "branch", "institution", "none"]
    purpose: str
    principal: Principal
    rm_key: str | None = None
    branch_code: str | None = None

    def predicate(self, col: str) -> tuple[str, dict[str, str]]:
        """SQL predicate on a party id column (a fixed alias.column, never input) and its
        parameters. Parameter names start with `scope_` to avoid clashes."""
        if not col.replace(".", "").replace("_", "").isalnum():
            raise ValueError("column must be a plain alias.column")
        if self.kind == "institution":
            return "TRUE", {}
        if self.kind == "rm" and self.rm_key:
            assigned = _ASSIGNED.format(cond="r.rm_key = :scope_rm")
            return _VISIBLE.format(col=col, assigned=assigned), {"scope_rm": self.rm_key}
        if self.kind == "branch" and self.branch_code:
            assigned = _ASSIGNED.format(cond="r.branch_code = :scope_branch")
            return _VISIBLE.format(col=col, assigned=assigned), {"scope_branch": self.branch_code}
        return "FALSE", {}

    @property
    def audited(self) -> bool:
        """Institution-wide reads by a person are audited on every customer they open."""
        return self.kind == "institution" and self.principal.kind == "user"


async def resolve(
    conn: AsyncConnection, principal: Principal, purpose: str | None
) -> CustomerScope:
    """Work out the caller's scope inside their tenant transaction."""
    if principal.kind == "machine":
        return CustomerScope("institution", purpose or "machine_tool", principal)
    role = principal.role
    if role == "compliance":
        if purpose not in COMPLIANCE_PURPOSES:
            raise Problem(
                403,
                f"State a purpose in the {PURPOSE_HEADER} header: "
                + ", ".join(sorted(COMPLIANCE_PURPOSES)),
            )
        return CustomerScope("institution", purpose, principal)
    if role == "adviser":
        # Advisers review plans institution-wide under one fixed, audited purpose (plan choice F1).
        return CustomerScope("institution", "adviser_review", principal)
    if role in ("rm", "manager"):
        row = (
            await conn.execute(
                text("SELECT rm_key, branch_code FROM app_user WHERE user_id = :u"),
                {"u": principal.subject},
            )
        ).first()
        rm_key = row.rm_key if row else None
        branch = row.branch_code if row else None
        if role == "rm":
            return CustomerScope("rm", "relationship_service", principal, rm_key=rm_key)
        return CustomerScope("branch", "relationship_service", principal, branch_code=branch)
    return CustomerScope("none", purpose or "none", principal)


async def require_party(conn: AsyncConnection, scope: CustomerScope, customer_id: str) -> str:
    """The party id of a visible, non-merged customer key, or 404 (the same answer whether the
    customer does not exist or is out of scope, so scope does not leak existence)."""
    pred, params = scope.predicate("p.party_id")
    row = (
        await conn.execute(
            text(f"SELECT p.party_id FROM party p WHERE p.party_key = :key AND {pred}"),  # noqa: S608 - fixed predicate
            {"key": customer_id, **params},
        )
    ).first()
    if row is None:
        raise Problem(404, "Customer not found.")
    return str(row.party_id)


async def insight_visible(conn: AsyncConnection, scope: CustomerScope, insight_id: int) -> bool:
    """Whether the customer an insight belongs to is in scope."""
    pred, params = scope.predicate("i.party_id")
    row = (
        await conn.execute(
            text(f"SELECT 1 FROM insight i WHERE i.insight_id = :id AND {pred}"),  # noqa: S608 - fixed predicate
            {"id": insight_id, **params},
        )
    ).first()
    return row is not None


async def audit_access(
    conn: AsyncConnection,
    scope: CustomerScope,
    *,
    customer_id: str,
    view: str,
    historical: bool = False,
) -> None:
    """Record institution-wide reads (with their purpose) and every historical read."""
    if not (scope.audited or historical):
        return
    await record(
        conn,
        institution_id=scope.principal.institution_id,
        actor_type=scope.principal.kind,
        actor_id=scope.principal.subject,
        action="customer.read",
        outcome="success",
        target_type="customer",
        target_id=customer_id,
        details={"view": view, "purpose": scope.purpose, "historical": historical},
    )


CustomerReader = Annotated[Principal, Depends(require("customer:read"))]


@dataclass(frozen=True)
class ScopedCaller:
    principal: Principal
    purpose: str | None


def scoped_caller(
    principal: CustomerReader,
    purpose: Annotated[
        Purpose | None,
        Header(
            alias=PURPOSE_HEADER,
            description="Why the caller needs customer data. Required for compliance users "
            "(complaint_review, identity_review or audit_review); recorded in the audit log.",
        ),
    ] = None,
) -> ScopedCaller:
    return ScopedCaller(principal, purpose)


ScopedReader = Annotated[ScopedCaller, Depends(scoped_caller)]
