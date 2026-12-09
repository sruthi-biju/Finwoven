"""Assistant gap log (Phase 4 S9b; owner request 2026-12-09).

A question no approved tool fits is recorded, with personal details removed, so admin and
compliance can see which questions recur and decide which approved tool to build next. Nothing
is generated from the log: a new tool still goes through code, tests and review.

Redaction is deterministic and errs towards removing words. The raw question is never stored:
links, e-mail addresses, customer and other ids, numbers, any word that is part of a customer's
or user's name in this institution, and other capitalised words that are not known acronyms are
replaced with placeholders before the text reaches the database.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import text

from app.assistant.service import STOPWORDS
from app.assistant.tools import TOOLS
from app.auth.principal import Principal

MAX_STORED = 300
_LINK = re.compile(r"(https?://\S+|www\.\S+)", re.IGNORECASE)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b")
_ID = re.compile(r"\b[A-Za-z]{1,10}[-_]?\d{3,}[A-Za-z0-9-]*\b")
_NUMBER = re.compile(r"[+]?\d[\d,./:-]*")
_HANDLE = re.compile(r"@\w+")
_APOS = "'\u2019-"
_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*")
_SENTENCE_END = re.compile(r"[.!?]\s*$")
# Capitalised words that are safe to keep: banking acronyms and question words.
KEEP = frozenset(
    {
        "I",
        "CRM",
        "RM",
        "EMI",
        "KYC",
        "NRI",
        "FD",
        "RD",
        "SIP",
        "ETF",
        "IPO",
        "UPI",
        "NEFT",
        "RTGS",
        "IMPS",
        "ATM",
        "PAN",
        "INR",
        "USD",
    }
)

_NAME_TOKENS_SQL = """
    SELECT DISTINCT lower(t) AS token
    FROM (
        SELECT unnest(regexp_split_to_array(display_name, '[\\s,.]+')) AS t FROM party
        UNION ALL
        SELECT unnest(regexp_split_to_array(display_name, '[\\s,.]+')) FROM app_user
    ) names
    WHERE lower(t) = ANY(:words)
"""


def redact(question: str, customer_key: str, name_tokens: set[str]) -> tuple[str, int]:
    """The question with personal details replaced, and how many replacements were made."""
    count = 0

    def sub(pattern: re.Pattern[str], placeholder: str, value: str) -> str:
        nonlocal count
        new, n = pattern.subn(placeholder, value)
        count += n
        return new

    out = question.replace("\r", " ").replace("\n", " ")
    if customer_key:
        out = sub(re.compile(re.escape(customer_key), re.IGNORECASE), "[customer]", out)
    out = sub(_LINK, "[link]", out)
    out = sub(_EMAIL, "[email]", out)
    out = sub(_HANDLE, "[handle]", out)
    out = sub(_ID, "[id]", out)
    out = sub(_NUMBER, "[number]", out)

    pieces: list[str] = []
    last = 0
    for m in _WORD.finditer(out):
        word = m.group(0)
        before = out[last : m.start()]
        pieces.append(before)
        first_of_sentence = not "".join(pieces).strip() or bool(
            _SENTENCE_END.search("".join(pieces))
        )
        lower = word.lower().strip(_APOS)
        capitalised = word[0].isupper() and word not in KEEP and not first_of_sentence
        if lower in name_tokens or capitalised:
            pieces.append("[name]")
            count += 1
        else:
            pieces.append(word)
        last = m.end()
    pieces.append(out[last:])
    cleaned = re.sub(r"\s+", " ", "".join(pieces)).strip()
    return cleaned[:MAX_STORED] or "[redacted]", count


def question_key(redacted: str) -> str:
    """Grouping key: lower case, letters and placeholders only, single spaces."""
    key = re.sub(r"[^a-z\[\] ]+", " ", redacted.lower())
    key = re.sub(r"\b(this|the|that|my) (customer|client)\b", "[customer]", key)
    return re.sub(r"\s+", " ", key).strip()[:MAX_STORED] or "[redacted]"


def nearest_tools(key: str, limit: int = 3) -> list[str]:
    """Approved tools whose name or description shares the most words with the question."""
    words = {w for w in re.findall(r"[a-z]{3,}", key) if w not in STOPWORDS}
    scored: list[tuple[int, str]] = []
    for name, tool in TOOLS.items():
        described = f"{name.replace('_', ' ')} {tool.description}".lower()
        vocab = set(re.findall(r"[a-z]{3,}", described))
        overlap = len(words & vocab)
        if overlap:
            scored.append((overlap, name))
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [name for _, name in scored[:limit]]


async def record_gap(conn: Any, principal: Principal, question: str, customer_key: str) -> None:
    """Store one gap for a signed-in user (machine clients have no user to attribute it to)."""
    if principal.kind != "user":
        return
    words = sorted({w.lower().strip(_APOS) for w in _WORD.findall(question)})
    tokens: set[str] = set()
    if words:
        rows = (await conn.execute(text(_NAME_TOKENS_SQL), {"words": words})).all()
        tokens = {r.token for r in rows if r.token and len(r.token) >= 2}
    redacted, count = redact(question, customer_key, tokens)
    key = question_key(redacted)
    await conn.execute(
        text(
            "INSERT INTO assistant_gap (institution_id, user_id, role, question, question_key,"
            " nearest_tools, redactions) VALUES (:inst, :user, :role, :q, :key, :tools, :n)"
        ),
        {
            "inst": principal.institution_id,
            "user": uuid.UUID(principal.subject),
            "role": principal.role or "unknown",
            "q": redacted,
            "key": key,
            "tools": nearest_tools(key),
            "n": count,
        },
    )
