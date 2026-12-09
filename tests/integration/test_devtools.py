"""Developer commands behind dev.py, run against finwoven_test only (never dev data)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import psycopg
import pytest

from app.auth import machine_tokens
from app.auth.passwords import verify_password
from app.core.settings import Settings, get_settings
from app.devtools import __main__ as devtools_cli
from app.devtools import openapi as openapi_tool
from app.devtools import seed_users

REPO_ROOT = Path(__file__).resolve().parents[2]


def _read_credentials(path: Path) -> dict[str, str]:
    rows = [line.split("\t", 1) for line in path.read_text(encoding="utf-8").splitlines()]
    return {row[0]: row[1] for row in rows if len(row) == 2 and not row[0].startswith("#")}


def _hash_for(settings: Settings, username: str) -> str:
    with psycopg.connect(settings.pg_conninfo("migrator")) as conn:
        row = conn.execute(
            "SELECT password_hash FROM app_user WHERE username = %s", (username,)
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_seed_users_is_idempotent_and_keeps_passwords(
    settings: Settings, migrated_db: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    creds = tmp_path / "var" / "seed-users.txt"
    assert seed_users.run(database=migrated_db, reset_passwords=True, credentials_file=creds) == 0
    first = _read_credentials(creds)
    assert set(first) == {f"{role}.demo" for role in seed_users.ROLES}
    for username, password in first.items():
        assert verify_password(_hash_for(settings, username), password)

    # A second run changes nothing and keeps the recorded passwords.
    assert seed_users.run(database=migrated_db, credentials_file=creds) == 0
    assert _read_credentials(creds) == first
    assert "unchanged" in capsys.readouterr().out

    # --reset-passwords rotates them, and the new ones verify.
    assert seed_users.run(database=migrated_db, reset_passwords=True, credentials_file=creds) == 0
    rotated = _read_credentials(creds)
    assert rotated["rm.demo"] != first["rm.demo"]
    assert verify_password(_hash_for(settings, "rm.demo"), rotated["rm.demo"])
    assert not verify_password(_hash_for(settings, "rm.demo"), first["rm.demo"])


def test_token_command_issues_a_verifiable_scoped_token(
    capsys: pytest.CaptureFixture[str],
) -> None:
    institution = uuid.uuid4()
    code = devtools_cli.main(
        ["token", "--institution-id", str(institution), "--scope", "customer:read"]
    )
    assert code == 0
    principal = machine_tokens.verify(get_settings(), capsys.readouterr().out.strip())
    assert principal.institution_id == institution
    assert principal.can("customer:read")
    assert not principal.can("audit:read")


def test_openapi_export_matches_the_committed_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "docs" / "api" / "openapi.json"
    out.parent.mkdir(parents=True)
    # run() prints the path relative to the repo, so write inside a repo-shaped tmp tree.
    original_root = openapi_tool.REPO_ROOT
    openapi_tool.REPO_ROOT = tmp_path
    try:
        assert openapi_tool.run(out) == 0
    finally:
        openapi_tool.REPO_ROOT = original_root
    generated = json.loads(out.read_text(encoding="utf-8"))
    committed = json.loads((REPO_ROOT / "docs" / "api" / "openapi.json").read_text("utf-8"))
    assert generated == committed, "run: python scripts/dev.py gen-client"
    assert "wrote" in capsys.readouterr().out
