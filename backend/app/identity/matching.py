"""Deterministic candidate matching on approved attributes (handbook §4 identity step 2; owner
decision D1, 2026-12-09).

Inputs are keyed match hashes only (app.identity.tokens); names are never used. Rules, most
specific first:
- R1 auto-link: national ID and date of birth both equal those of exactly one party.
- R2 review:   national ID equal but date of birth differs or is missing on either side.
- R3 review:   no national ID on the subject; date of birth and mobile both equal.
- Several parties matching any rule is ambiguous: review, never auto-link.
Anything else is no candidate. Thresholds are conservative by design: an auto-link needs two
independent exact keys, one of them a unique identifier.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

Outcome = Literal["auto_link", "review", "none"]


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    rule: str
    party_ids: tuple[uuid.UUID, ...] = ()
    matched: tuple[str, ...] = ()

    @property
    def party_id(self) -> uuid.UUID | None:
        return self.party_ids[0] if len(self.party_ids) == 1 else None


@dataclass
class PartyKeys:
    """Current match keys of one party, by kind."""

    party_id: uuid.UUID
    keys: dict[str, bytes] = field(default_factory=dict)


NONE = Decision("none", "no_candidate")


def decide(subject: Mapping[str, bytes], candidates: list[PartyKeys]) -> Decision:
    """Decide how a subject (its match keys by kind) relates to candidate parties, which must be
    every party sharing at least one key with the subject."""
    nid, dob, mob = (subject.get(k) for k in ("national_id", "date_of_birth", "mobile"))
    if nid is not None:
        same_id = [c for c in candidates if c.keys.get("national_id") == nid]
        exact = [c for c in same_id if dob is not None and c.keys.get("date_of_birth") == dob]
        if len(exact) == 1:
            return Decision(
                "auto_link",
                "R1_national_id_and_dob",
                (exact[0].party_id,),
                ("national_id", "date_of_birth"),
            )
        if exact:
            return _review("R1_ambiguous", exact, ("national_id", "date_of_birth"))
        if same_id:
            return _review("R2_national_id_dob_differs", same_id, ("national_id",))
        return NONE
    if dob is not None and mob is not None:
        both = [
            c
            for c in candidates
            if c.keys.get("date_of_birth") == dob and c.keys.get("mobile") == mob
        ]
        if both:
            return _review("R3_dob_and_mobile", both, ("date_of_birth", "mobile"))
    return NONE


def _review(rule: str, found: list[PartyKeys], matched: tuple[str, ...]) -> Decision:
    ids = tuple(sorted((c.party_id for c in found), key=str))
    return Decision("review", rule, ids, matched)
