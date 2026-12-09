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
    assert s.llm_enabled is False
    assert s.llm_api_key.get_secret_value() == ""
    assert s.cookie_secure is True


@pytest.mark.parametrize("mode", ["real", "production", "", "SYNTHETIC"])
def test_non_synthetic_data_mode_rejected(mode: str) -> None:
    with pytest.raises(ValidationError, match="synthetic"):
        Settings(_env_file=None, data_mode=mode)  # type: ignore[call-arg]


def test_social_connector_cannot_be_enabled() -> None:
    with pytest.raises(ValidationError, match="social"):
        Settings(_env_file=None, feature_social=True)  # type: ignore[call-arg]


LLM_OK = {
    "llm_enabled": True,
    "llm_base_url": "https://gateway.example.test/v1",
    "llm_api_key": "sk-test-not-a-real-key",
    "llm_model": "azure/example-model-mini",
    "llm_spend_cap_usd": "20",
    "llm_price_input_per_mtok_usd": "0.40",
    "llm_price_output_per_mtok_usd": "1.60",
}


def test_llm_enabled_with_complete_config() -> None:
    s = Settings(_env_file=None, **LLM_OK)  # type: ignore[call-arg, arg-type]
    assert s.llm_enabled is True
    assert "sk-test" not in repr(s)
    assert "sk-test" not in str(s.model_dump())


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"llm_base_url": "http://gateway.example.test/v1"}, "https"),
        ({"llm_base_url": "https://user:pw@gateway.example.test/v1"}, "credentials"),
        ({"llm_base_url": ""}, "https"),
        ({"llm_api_key": " "}, "API_KEY"),
        ({"llm_model": ""}, "MODEL"),
        ({"llm_model": "model; rm -rf"}, "MODEL"),
        ({"llm_spend_cap_usd": "0"}, "SPEND_CAP"),
        ({"llm_price_output_per_mtok_usd": None}, "PRICE"),
    ],
)
def test_llm_enabled_needs_complete_config(change: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None, **{**LLM_OK, **change})  # type: ignore[call-arg, arg-type]


def test_llm_blank_example_values_load(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINWOVEN_LLM_PRICE_INPUT_PER_MTOK_USD", "")
    monkeypatch.setenv("FINWOVEN_LLM_SPEND_CAP_USD", "0")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.llm_price_input_per_mtok_usd is None and s.llm_enabled is False


def test_llm_local_http_allowed_for_test_servers() -> None:
    s = Settings(_env_file=None, **{**LLM_OK, "llm_base_url": "http://127.0.0.1:9/v1"})  # type: ignore[call-arg, arg-type]
    assert s.llm_enabled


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
