#!/usr/bin/env python3
"""Finwoven developer entry point (standard library only).

Works the same in PowerShell and bash:

    python scripts/dev.py doctor
    uv run python scripts/dev.py doctor

Commands are added slice by slice; see BUILD_PROMPTS.md.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
WEB = ROOT / "apps" / "web"
ENV_FILE = ROOT / ".env"
IS_WINDOWS = os.name == "nt"

# Agreed pins (handoff/PHASE0_CLAUDE_CODE_HANDOFF.md). Doctor compares tools against these.
PINS = {
    "uv": "0.13.13",
    "python": "3.14",
    "node": "26.14.0",
    "java": "21",
    "postgresql": "18.7",
    "neo4j": "2026.10.2",
}

MIN_RAM_GB = 8
WARN_RAM_GB = 16
MIN_CORES = 4
MIN_DISK_GB = 10
DEFAULT_PORTS = {
    "FINWOVEN_PG_PORT": 5432,
    "FINWOVEN_NEO4J_HTTP_PORT": 7474,
    "FINWOVEN_NEO4J_BOLT_PORT": 7687,
    "FINWOVEN_API_PORT": 8000,
    "FINWOVEN_WEB_PORT": 5173,
}


# --------------------------------------------------------------------------- helpers


def read_env_file(path: Path = ENV_FILE) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file (no interpolation, # comments)."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def env_value(key: str, default: str | None = None) -> str | None:
    if key in os.environ:
        return os.environ[key]
    return read_env_file().get(key, default)


def run_capture(cmd: list[str], timeout: float = 20.0) -> str | None:
    exe = shutil.which(cmd[0])
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    return (proc.stdout + proc.stderr).strip()


def total_ram_bytes() -> int | None:
    if IS_WINDOWS:

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return int(status.ullTotalPhys)
        return None
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return int(pages * page_size)
    except ValueError, OSError, AttributeError:
        return None


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def first_version(text: str | None, pattern: str = r"(\d+(?:\.\d+)+)") -> str | None:
    if not text:
        return None
    match = re.search(pattern, text)
    return match.group(1) if match else None


# --------------------------------------------------------------------------- doctor


@dataclass
class Check:
    name: str
    status: str  # OK, WARN, FAIL
    detail: str


def version_check(name: str, found: str | None, pin: str, required: bool = True) -> Check:
    if found is None:
        return Check(name, "FAIL" if required else "WARN", f"not found (agreed pin {pin})")
    if found == pin or found.startswith(pin + "."):
        return Check(name, "OK", f"{found} (pin {pin})")
    if found.split(".")[0] == pin.split(".", maxsplit=1)[0]:
        return Check(name, "WARN", f"{found} differs from pin {pin} (same major)")
    return Check(name, "FAIL", f"{found} does not match pin {pin}")


def find_neo4j_version() -> str | None:
    home = env_value("FINWOVEN_NEO4J_HOME")
    candidates: list[list[str]] = []
    if home:
        exe = Path(home) / "bin" / ("neo4j.bat" if IS_WINDOWS else "neo4j")
        candidates.append([str(exe), "--version"])
    candidates.append(["neo4j", "--version"])
    for cmd in candidates:
        if Path(cmd[0]).is_file():
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
                found = first_version(proc.stdout + proc.stderr)
                if found:
                    return found
            except OSError, subprocess.TimeoutExpired:
                continue
        else:
            found = first_version(run_capture(cmd, timeout=60))
            if found:
                return found
    return None


def find_postgres_version() -> str | None:
    pg_bin = env_value("FINWOVEN_PG_BIN")
    if pg_bin:
        exe = Path(pg_bin) / ("postgres.exe" if IS_WINDOWS else "postgres")
        if exe.is_file():
            try:
                proc = subprocess.run(
                    [str(exe), "--version"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                return first_version(proc.stdout)
            except OSError:
                return None
    return first_version(run_capture(["psql", "--version"]))


def doctor_checks(require_services: bool) -> list[Check]:
    checks: list[Check] = []
    checks.append(
        Check(
            "os",
            "OK",
            f"{platform.system()} {platform.release()} ({platform.machine()})",
        )
    )

    ram = total_ram_bytes()
    if ram is None:
        checks.append(Check("ram", "WARN", "could not read total RAM"))
    else:
        gb = ram / 1024**3
        status = "FAIL" if gb < MIN_RAM_GB - 0.5 else ("WARN" if gb < WARN_RAM_GB - 0.5 else "OK")
        checks.append(
            Check(
                "ram",
                status,
                f"{gb:.1f} GB (min {MIN_RAM_GB}, recommended {WARN_RAM_GB})",
            )
        )

    machine = platform.machine().lower()
    if IS_WINDOWS and machine in {"arm64", "aarch64"}:
        checks.append(
            Check(
                "arch",
                "FAIL",
                "Windows ARM64: psycopg-binary 3.3.10 publishes no win_arm64 wheel for Python 3.14 "
                "(see PROJECT_STATUS.md open items)",
            )
        )

    cores = os.cpu_count() or 0
    checks.append(
        Check(
            "cpu",
            "OK" if cores >= MIN_CORES else "FAIL",
            f"{cores} logical cores (min {MIN_CORES})",
        )
    )

    free_gb = shutil.disk_usage(ROOT).free / 1024**3
    checks.append(
        Check(
            "disk",
            "OK" if free_gb >= MIN_DISK_GB else "FAIL",
            f"{free_gb:.1f} GB free at {ROOT.anchor or '/'} (min {MIN_DISK_GB})",
        )
    )

    checks.append(version_check("uv", first_version(run_capture(["uv", "--version"])), PINS["uv"]))
    py = run_capture(["uv", "run", "--project", str(BACKEND), "--no-sync", "python", "--version"])
    if py is None or "error" in py.lower():
        py = None
        if (BACKEND / "pyproject.toml").exists():
            py = run_capture(["uv", "python", "find", PINS["python"]])
            py = run_capture([py, "--version"]) if py and Path(py).exists() else None
    checks.append(version_check("python (uv)", first_version(py), PINS["python"]))
    checks.append(
        version_check("node", first_version(run_capture(["node", "--version"])), PINS["node"])
    )
    java = first_version(run_capture(["java", "-version"]), r'version "(\d+)')
    checks.append(version_check("java", java, PINS["java"]))
    checks.append(version_check("postgresql", find_postgres_version(), PINS["postgresql"]))
    checks.append(version_check("neo4j", find_neo4j_version(), PINS["neo4j"]))

    service_ports = {
        "FINWOVEN_PG_PORT",
        "FINWOVEN_NEO4J_HTTP_PORT",
        "FINWOVEN_NEO4J_BOLT_PORT",
    }
    for key, default in DEFAULT_PORTS.items():
        port = int(env_value(key, str(default)) or default)
        in_use = port_in_use(port)
        if key in service_ports:
            if in_use:
                checks.append(Check(f"port {port}", "OK", f"{key}: service listening on 127.0.0.1"))
            else:
                checks.append(
                    Check(
                        f"port {port}",
                        "FAIL" if require_services else "WARN",
                        f"{key}: nothing listening on 127.0.0.1 (start-services?)",
                    )
                )
        else:
            checks.append(
                Check(
                    f"port {port}",
                    "WARN" if in_use else "OK",
                    f"{key}: {'already in use' if in_use else 'free'}",
                )
            )

    data_mode = env_value("FINWOVEN_DATA_MODE")
    if not ENV_FILE.exists():
        checks.append(Check(".env", "WARN", "missing; run: python scripts/dev.py init-secrets"))
    elif data_mode != "synthetic":
        checks.append(
            Check(".env", "FAIL", f"FINWOVEN_DATA_MODE={data_mode!r}; must be 'synthetic'")
        )
    else:
        checks.append(Check(".env", "OK", "present, FINWOVEN_DATA_MODE=synthetic"))
    return checks


def cmd_doctor(args: argparse.Namespace) -> int:
    checks = doctor_checks(require_services=args.require_services)
    width = max(len(c.name) for c in checks)
    for c in checks:
        print(f"[{c.status:<4}] {c.name:<{width}}  {c.detail}")
    failed = [c for c in checks if c.status == "FAIL"]
    warned = [c for c in checks if c.status == "WARN"]
    print(f"\n{len(checks)} checks: {len(failed)} failed, {len(warned)} warnings")
    return 1 if failed else 0


# --------------------------------------------------------------------------- main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dev.py", description="Finwoven developer commands")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="check this device against the agreed minimums and pins")
    p.add_argument(
        "--require-services",
        action="store_true",
        help="fail (not warn) when PostgreSQL or Neo4j is not listening",
    )
    p.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
