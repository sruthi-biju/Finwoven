"""Repository secret scan (Phase 6 S4, security review).

Every tracked file is scanned for credential shapes (private keys, cloud and GitHub tokens, API
keys, JWTs), real-looking email addresses and filled-in secrets in .env.example. Test fixtures
that need a key-shaped string say "not-real" in it. A .env file must never be tracked."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SECRET_SHAPES = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,})"),
    "API key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "JWT": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
# Reserved example domains (RFC 2606) and the commit attribution address.
ALLOWED_EMAIL = re.compile(
    r"@(([a-z0-9-]+\.)*example\.(test|com|org|net)|example\.(test|com|org|net)"
    r"|noreply\.github\.com|anthropic\.com)$"
)
SECRET_KEYS = re.compile(r"^(FINWOVEN_[A-Z_]*(PASSWORD|SECRET|API_KEY))=(.*)$")


def _tracked() -> list[Path]:
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(  # noqa: S603 (fixed arguments)
        [git, "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout
    return [ROOT / p for p in out.decode().split("\0") if p]


def _text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:  # listed but deleted in the working tree
        return None
    if b"\0" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def test_no_credentials_in_tracked_files() -> None:
    hits = []
    for path in _tracked():
        body = _text(path)
        if body is None:
            continue
        for number, line in enumerate(body.splitlines(), 1):
            for name, shape in SECRET_SHAPES.items():
                m = shape.search(line)
                if m and "not-real" not in m.group(0):
                    hits.append(f"{path.relative_to(ROOT)}:{number}: {name}")
    assert hits == []


def test_only_example_email_addresses() -> None:
    hits = []
    for path in _tracked():
        body = _text(path)
        if body is None:
            continue
        for m in EMAIL.finditer(body):
            address = m.group(0).lower()
            if not ALLOWED_EMAIL.search(address):
                # Report the file and domain only, never the address itself.
                hits.append(f"{path.relative_to(ROOT)}: @{address.split('@', 1)[1]}")
    assert hits == []


def test_no_env_file_tracked_and_template_holds_no_secrets() -> None:
    names = {p.relative_to(ROOT).as_posix() for p in _tracked()}
    assert not {n for n in names if Path(n).name == ".env" or Path(n).name.startswith(".env.")} - {
        ".env.example"
    }
    filled = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        m = SECRET_KEYS.match(line.strip())
        if m and m.group(3) and not m.group(3).startswith("CHANGE_ME"):
            filled.append(m.group(1))
    assert filled == []
