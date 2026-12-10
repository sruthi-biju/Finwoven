"""Who is calling, and what they may do.

PHASE 0 PLACEHOLDER: the role -> permission map below is the minimum needed to deny by default and
to protect the phase 0 endpoints. Purpose-based and customer-scoped authorisation (GOV-01) replaces
it in phase 4; it is not an approved entitlement model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Literal
from uuid import UUID

Role = Literal["rm", "manager", "compliance", "admin", "adviser"]
Permission = Literal[
    "customer:read",
    "audit:read",
    "identity:review",
    "pipeline:read",
    "rules:read",
    "rules:write",
    "rules:approve",
    "insight:review",
    "action:propose",
    "action:approve",
    "wealth:write",
    "research:review",
    "wealth:review",
    "privacy:erase",
    "records:correct",
    "records:approve",
]

ROLE_PERMISSIONS: Final[dict[str, frozenset[str]]] = {
    # Relationship managers and managers confirm or dismiss a customer's needs (CORE-08).
    # Both take on follow-ups from insights; only managers approve sales follow-ups, and never
    # their own (four eyes, enforced in the database too).
    # Wealth fact-finds (consent, finances, goals, questionnaire) are recorded by the people who
    # serve the customer; compliance reads them with a purpose but does not write them.
    # Correction requests (ADR-073): the people who serve the customer, and compliance, may ask
    # for a bank record to be corrected; only compliance approves, never its own request.
    "rm": frozenset(
        {"customer:read", "insight:review", "action:propose", "wealth:write", "records:correct"}
    ),
    "manager": frozenset(
        {
            "customer:read",
            "insight:review",
            "action:propose",
            "action:approve",
            "wealth:write",
            "records:correct",
        }
    ),
    # Identity decisions sit with compliance, not relationship managers (separation of duties).
    # Rule versions: admin or compliance may draft; only compliance approves, and never its own
    # draft (four eyes, enforced in the database too).
    "compliance": frozenset(
        {
            "customer:read",
            "audit:read",
            "identity:review",
            "pipeline:read",
            "rules:read",
            "rules:write",
            "rules:approve",
            # Material sector research events (Phase 5B) until an analyst role exists.
            "research:review",
            # Erasure of a customer's optional wealth data on request (Phase 6, ADR-069):
            # decided by a compliance user who did not ask (four eyes).
            "privacy:erase",
            "records:correct",
            "records:approve",
        }
    ),
    "admin": frozenset({"audit:read", "pipeline:read", "rules:read", "rules:write"}),
    # Advisers (Phase 5E) review RM game plans before any regulated recommendation: suitability,
    # conflicts, terms and consent. They read customers to do so but never write fact-finds.
    "adviser": frozenset({"customer:read", "wealth:review"}),
}
MACHINE_SCOPES: Final[frozenset[str]] = frozenset({"customer:read", "health:read"})


@dataclass(frozen=True)
class Principal:
    kind: Literal["user", "machine"]
    subject: str
    institution_id: UUID
    role: str | None = None
    username: str | None = None
    display_name: str | None = None
    scopes: frozenset[str] = field(default_factory=frozenset)

    @property
    def permissions(self) -> frozenset[str]:
        if self.kind == "machine":
            return self.scopes
        return ROLE_PERMISSIONS.get(self.role or "", frozenset())

    def can(self, permission: str) -> bool:
        return permission in self.permissions
