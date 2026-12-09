"""Typed settings loaded from environment variables and the git-ignored .env file.

Every host, port and credential comes from here so the same code can later run anywhere
(deployment-independent, ADR-014). Defaults are closed: synthetic data, flags off, LLM disabled.
"""

from __future__ import annotations

import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import quote, urlsplit

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]

PgRole = Literal["app", "worker", "migrator"]
LLM_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:-]{0,119}$")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class DataModeError(RuntimeError):
    """Raised when anything other than synthetic data mode is configured."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FINWOVEN_",
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "test", "ci"] = "development"
    data_mode: str = "synthetic"
    log_level: str = "INFO"

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    allowed_origins: str = "http://127.0.0.1:8000,http://localhost:8000"

    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    pg_db: str = "finwoven"
    pg_test_db: str = "finwoven_test"
    pg_superuser: str = "postgres"
    pg_superuser_password: SecretStr = SecretStr("")
    pg_migrator_password: SecretStr = SecretStr("")
    pg_app_password: SecretStr = SecretStr("")
    pg_worker_password: SecretStr = SecretStr("")
    pg_pool_size: int = Field(default=5, ge=1, le=20)
    pg_bin: str = ""  # folder with pg_dump/pg_restore of the server's major version (install)

    neo4j_uri: str = "bolt://127.0.0.1:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    neo4j_database: str = "neo4j"
    neo4j_retry_seconds: float = Field(default=5.0, ge=0, le=60)
    neo4j_home: str = ""  # Neo4j install folder (bin/neo4j-admin), set by the install scripts
    java_home: str = ""  # the Java 21 Neo4j runs on
    neo4j_conf: str = ""  # the neo4j.conf the service uses (offline neo4j-admin needs it)

    session_secret: SecretStr = SecretStr("")
    session_idle_minutes: int = Field(default=30, ge=1, le=240)
    session_absolute_hours: int = Field(default=8, ge=1, le=24)
    cookie_secure: bool = True
    machine_token_secret: SecretStr = SecretStr("")
    machine_token_max_minutes: int = Field(default=15, ge=1, le=60)
    login_max_attempts: int = Field(default=5, ge=1)
    login_window_seconds: int = Field(default=300, ge=1)
    match_key_secret: SecretStr = SecretStr("")

    worker_batch_size: int = Field(default=50, ge=1, le=1000)
    worker_lease_seconds: int = Field(default=30, ge=1)
    worker_poll_seconds: float = Field(default=5.0, gt=0)
    worker_max_attempts: int = Field(default=5, ge=1)

    feature_wealth: bool = False
    feature_social: bool = False
    # Optional OpenAI-compatible model gateway (ADR-052, decision D18). Off by default; the key
    # lives only in the git-ignored .env and is never logged, returned or put in a prompt.
    llm_enabled: bool = False
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_spend_cap_usd: Decimal = Field(default=Decimal(0), ge=0, le=1000)
    llm_price_input_per_mtok_usd: Decimal | None = Field(default=None, ge=0, le=1000)
    llm_price_output_per_mtok_usd: Decimal | None = Field(default=None, ge=0, le=1000)
    llm_max_output_tokens: int = Field(default=800, ge=16, le=8000)
    llm_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    llm_ca_bundle: str = ""  # optional PEM file for a company TLS proxy; system store otherwise
    assistant_gap_retention_days: int = Field(default=180, ge=7, le=3650)

    web_dist: Path = REPO_ROOT / "apps" / "web" / "dist"
    serve_web: bool = False

    @field_validator("data_mode")
    @classmethod
    def _synthetic_only(cls, value: str) -> str:
        if value != "synthetic":
            raise ValueError("FINWOVEN_DATA_MODE must be 'synthetic' (no real data is permitted)")
        return value

    @field_validator("feature_social")
    @classmethod
    def _social_disabled(cls, value: bool) -> bool:
        if value:
            raise ValueError("the personal social connector is disabled until LIVE-01 gates pass")
        return value

    @field_validator("llm_price_input_per_mtok_usd", "llm_price_output_per_mtok_usd", mode="before")
    @classmethod
    def _blank_price_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _llm_complete_when_enabled(self) -> Self:
        if not self.llm_enabled:
            return self
        problems = []
        url = urlsplit(self.llm_base_url)
        if (
            not (url.scheme == "https" or (url.scheme == "http" and url.hostname in _LOCAL_HOSTS))
            or not url.hostname
        ):
            problems.append("FINWOVEN_LLM_BASE_URL must be an https:// URL")
        if url.username or url.password or url.query or url.fragment:
            problems.append("FINWOVEN_LLM_BASE_URL must not hold credentials, a query or a #")
        if not self.llm_api_key.get_secret_value().strip():
            problems.append("FINWOVEN_LLM_API_KEY is empty")
        if not LLM_MODEL_ID.match(self.llm_model):
            problems.append("FINWOVEN_LLM_MODEL must be one of the gateway's model ids")
        if self.llm_spend_cap_usd <= 0:
            problems.append("FINWOVEN_LLM_SPEND_CAP_USD must be above 0")
        if self.llm_price_input_per_mtok_usd is None or self.llm_price_output_per_mtok_usd is None:
            problems.append(
                "FINWOVEN_LLM_PRICE_INPUT_PER_MTOK_USD and"
                " FINWOVEN_LLM_PRICE_OUTPUT_PER_MTOK_USD are needed to enforce the spend cap"
            )
        if problems:
            raise ValueError("LLM enabled but not configured: " + "; ".join(problems))
        return self

    @property
    def origins(self) -> frozenset[str]:
        return frozenset(o.strip() for o in self.allowed_origins.split(",") if o.strip())

    def pg_password(self, role: PgRole) -> str:
        secret = {
            "app": self.pg_app_password,
            "worker": self.pg_worker_password,
            "migrator": self.pg_migrator_password,
        }[role]
        return secret.get_secret_value()

    def pg_url(self, role: PgRole, *, database: str | None = None, driver: str = "psycopg") -> str:
        user = f"finwoven_{role}"
        password = quote(self.pg_password(role), safe="")
        db = database or self.pg_db
        return f"postgresql+{driver}://{user}:{password}@{self.pg_host}:{self.pg_port}/{db}"

    def pg_conninfo(self, role: PgRole, *, database: str | None = None) -> str:
        """libpq conninfo string for raw psycopg connections (LISTEN/NOTIFY, admin tasks)."""
        return make_conninfo(
            host=self.pg_host,
            port=self.pg_port,
            dbname=database or self.pg_db,
            user=f"finwoven_{role}",
            password=self.pg_password(role),
            application_name=f"finwoven-{role}",
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def assert_synthetic(settings: Settings) -> None:
    """Data-mode guard used by the API, worker and simulator entry points."""
    if settings.data_mode != "synthetic":  # pragma: no cover - the validator already rejects it
        raise DataModeError("FINWOVEN_DATA_MODE must be 'synthetic'")
