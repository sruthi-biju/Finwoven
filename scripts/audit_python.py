"""Audit the locked backend dependencies with pip-audit (fails on any known vulnerability).

Exports backend/uv.lock to a hashed requirements file so the audit sees exactly what is installed.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"


def main() -> int:
    uv = shutil.which("uv") or "uv"
    with tempfile.TemporaryDirectory() as tmp:
        req = Path(tmp) / "requirements.txt"
        subprocess.run(
            [
                uv,
                "export",
                "--project",
                str(BACKEND),
                "--locked",
                "--all-groups",
                "--format",
                "requirements-txt",
                "--no-emit-project",
                "-o",
                str(req),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--strict",
                "--disable-pip",
                "-r",
                str(req),
                "--progress-spinner",
                "off",
            ],
            check=False,
        )
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
