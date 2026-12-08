from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.settings import Settings


def test_defaults_are_closed() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.data_mode == "synthetic"
    assert s.api_host == "127.0.0.1"
    assert s.pg_host == "127.0.0.1"
    assert s.neo4j_uri.startswith("bolt://127.0.0.1")
    assert s.feature_wealth is False
    assert s.feature_social is False
    assert s.llm_provider == "disabled"
    assert s.cookie_secure is True


@pytest.mark.parametrize("mode", ["real", "production", "", "SYNTHETIC"])
def test_non_synthetic_data_mode_rejected(mode: str) -> None:
    with pytest.raises(ValidationError, match="synthetic"):
        Settings(_env_file=None, data_mode=mode)  # type: ignore[call-arg]


def test_social_connector_cannot_be_enabled() -> None:
    with pytest.raises(ValidationError, match="social"):
        Settings(_env_file=None, feature_social=True)  # type: ignore[call-arg]


def test_llm_provider_only_disabled() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_provider="openai")  # type: ignore[call-arg]


def test_env_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINWOVEN_PG_PORT", "6543")
    assert Settings(_env_file=None).pg_port == 6543  # type: ignore[call-arg]


def test_pg_url_quotes_password_and_hides_it_in_repr() -> None:
    s = Settings(_env_file=None, pg_app_password="p@ss/word")  # type: ignore[call-arg]
    assert "p%40ss%2Fword" in s.pg_url("app")
    assert "finwoven_app" in s.pg_url("app")
    assert "p@ss/word" not in repr(s)


def test_origins_parsed() -> None:
    s = Settings(_env_file=None, allowed_origins=" http://a:1 ,http://b:2,")  # type: ignore[call-arg]
    assert s.origins == frozenset({"http://a:1", "http://b:2"})
