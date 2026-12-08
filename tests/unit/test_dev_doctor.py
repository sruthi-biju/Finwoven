"""dev.py doctor helpers (standard library only, loaded from scripts/)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("finwoven_dev", ROOT / "scripts" / "dev.py")
assert _spec and _spec.loader
dev = importlib.util.module_from_spec(_spec)
sys.modules["finwoven_dev"] = dev  # dataclasses resolve their module through sys.modules
_spec.loader.exec_module(dev)


def test_neo4j_version_ignores_java_error_text() -> None:
    # CI regression: Neo4j printed this with Java 17 and doctor read it as the Neo4j version.
    text = "Unsupported Java 17.0.21.1 detected. Please use Java(TM) 21 or Java(TM) 25."
    assert dev.first_version(text, dev.NEO4J_VERSION_RE) is None
    assert dev.first_version("neo4j 2026.10.2", dev.NEO4J_VERSION_RE) == "2026.10.2"


def test_version_check_outcomes() -> None:
    assert dev.version_check("java", "21", "21").status == "OK"
    assert dev.version_check("java", "17", "21").status == "FAIL"
    assert dev.version_check("neo4j", None, "2026.10.2").status == "FAIL"
    assert dev.version_check("postgresql", "18.6", "18.7").status == "WARN"


def test_java_home_must_hold_java(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FINWOVEN_JAVA_HOME", str(tmp_path / "missing"))
    assert dev.find_java_version() is None
