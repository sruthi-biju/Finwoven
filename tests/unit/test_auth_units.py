from __future__ import annotations

import uuid

from app.auth.identity import (
    AuthenticatedUser,
    IdentityProvider,
    LocalPasswordProvider,
    LoginAttempt,
)
from app.auth.passwords import hash_password, verify_password
from app.auth.principal import ROLE_PERMISSIONS, Principal
from app.auth.rate_limit import SlidingWindowLimiter
from app.auth.sessions import csrf_matches, csrf_token, new_token, token_hash
from app.core.settings import Settings


def test_argon2id_hash_and_verify() -> None:
    h = hash_password("synthetic-secret")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "synthetic-secret")
    assert not verify_password(h, "other")
    assert not verify_password(None, "synthetic-secret")
    assert not verify_password("not-a-hash", "x")


def test_session_tokens_are_256_bit_and_hashed() -> None:
    t = new_token()
    assert len(t) == 43
    digest = token_hash(t)
    assert digest is not None
    assert len(digest) == 32
    assert new_token() != t
    assert token_hash("short") is None
    assert token_hash("!!!not base64!!!") is None


def test_csrf_bound_to_session() -> None:
    s = Settings(_env_file=None, session_secret="k" * 64)  # type: ignore[call-arg]
    a, b = new_token(), new_token()
    assert csrf_matches(s, a, csrf_token(s, a))
    assert not csrf_matches(s, a, csrf_token(s, b))
    assert not csrf_matches(s, a, None)
    assert not csrf_matches(s, a, "")


def test_rate_limiter_window() -> None:
    lim = SlidingWindowLimiter(max_attempts=2, window_seconds=10)
    assert lim.retry_after("k", now=0) == 0
    lim.hit("k", now=0)
    lim.hit("k", now=1)
    assert lim.retry_after("k", now=2) == 8
    assert lim.retry_after("k", now=9.5) == 1
    assert lim.retry_after("k", now=10) == 0
    lim.hit("k", now=11)
    lim.reset("k")
    assert lim.retry_after("k", now=11) == 0


def test_permissions_deny_by_default() -> None:
    inst = uuid.uuid4()
    assert (
        Principal(kind="user", subject="u", institution_id=inst, role="unknown").permissions
        == frozenset()
    )
    assert not Principal(kind="user", subject="u", institution_id=inst, role="admin").can(
        "customer:read"
    )
    assert Principal(kind="user", subject="u", institution_id=inst, role="rm").can("customer:read")
    assert set(ROLE_PERMISSIONS) == {"rm", "manager", "compliance", "admin", "adviser"}
    # The adviser (Phase 5E) reads customers and reviews plans; it writes nothing else.
    assert ROLE_PERMISSIONS["adviser"] == {"customer:read", "wealth:review"}


def test_identity_provider_seam() -> None:
    """Any object with `authenticate` satisfies the seam; routes depend only on the protocol."""

    class FakeOidc:
        async def authenticate(self, username: str, password: str) -> LoginAttempt:
            user = AuthenticatedUser(uuid.uuid4(), uuid.uuid4(), username, "x", "rm")
            return LoginAttempt(user=user, known_institution_id=user.institution_id)

    providers: list[IdentityProvider] = [FakeOidc()]
    assert providers
    assert hasattr(LocalPasswordProvider, "authenticate")
