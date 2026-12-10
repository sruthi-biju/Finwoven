"""Backup pruning picks only manifest folders older than the window (Phase 6 S5)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.devtools.drill import run_prune, stale_backups

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _backup(root: Path, name: str, made: datetime | None) -> Path:
    folder = root / name
    folder.mkdir()
    if made is not None:
        (folder / "manifest.json").write_text(json.dumps({"created_at": made.isoformat()}))
    return folder


def test_only_old_manifest_folders_are_stale(tmp_path: Path) -> None:
    old = _backup(tmp_path, "old", NOW - timedelta(days=40))
    _backup(tmp_path, "recent", NOW - timedelta(days=3))
    _backup(tmp_path, "no-manifest", None)
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "manifest.json").write_text("{not json")
    assert [p for p, _ in stale_backups(tmp_path, 35, NOW)] == [old]


def test_prune_is_a_dry_run_without_yes(tmp_path: Path) -> None:
    old = _backup(tmp_path, "old", datetime.now(UTC) - timedelta(days=40))
    assert run_prune(days=35, apply=False, root=tmp_path) == 0
    assert old.exists()
    assert run_prune(days=35, apply=True, root=tmp_path) == 0
    assert not old.exists()
    assert run_prune(days=0, apply=True, root=tmp_path) == 2
