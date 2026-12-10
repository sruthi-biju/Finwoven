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
import secrets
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
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (proc.stdout + proc.stderr).strip()


def total_ram_bytes() -> int | None:
    # sys.platform (not IS_WINDOWS) so mypy checks only the branch for the platform it runs on.
    if sys.platform == "win32":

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
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullTotalPhys)
        return None
    else:
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return int(pages * page_size)
        except (ValueError, OSError, AttributeError):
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


def java_env() -> dict[str, str]:
    """Environment that points at the Java 21 chosen by the install scripts, if recorded."""
    env = dict(os.environ)
    java_home = env_value("FINWOVEN_JAVA_HOME")
    if java_home:
        env["JAVA_HOME"] = java_home
    return env


def find_java_version() -> str | None:
    """The Java that Neo4j uses (FINWOVEN_JAVA_HOME), else the first java on PATH."""
    java_home = env_value("FINWOVEN_JAVA_HOME")
    cmd = ["java", "-version"]
    if java_home:
        exe = Path(java_home) / "bin" / ("java.exe" if IS_WINDOWS else "java")
        if not exe.is_file():
            return None
        cmd[0] = str(exe)
    if not Path(cmd[0]).is_file():
        return first_version(run_capture(cmd), r'version "(\d+)')
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return first_version(proc.stdout + proc.stderr, r'version "(\d+)')


# Neo4j uses calendar versions (2026.10.2); match only that shape so a Java error message
# such as "Unsupported Java 17.0.21.1" is never read as the Neo4j version.
NEO4J_VERSION_RE = r"\b(20\d\d\.\d+\.\d+)\b"


def find_neo4j_version() -> str | None:
    home = env_value("FINWOVEN_NEO4J_HOME")
    candidates: list[list[str]] = []
    if home:
        exe = Path(home) / "bin" / ("neo4j.bat" if IS_WINDOWS else "neo4j")
        candidates.append([str(exe), "--version"])
    which = shutil.which("neo4j")
    if which:
        candidates.append([which, "--version"])
    for cmd in candidates:
        if not Path(cmd[0]).is_file():
            continue
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=60, check=False, env=java_env()
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        found = first_version(proc.stdout + proc.stderr, NEO4J_VERSION_RE)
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
    checks.append(version_check("java", find_java_version(), PINS["java"]))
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


# --------------------------------------------------------------------------- secrets and .env

SECRET_PLACEHOLDER_PREFIX = "CHANGE_ME"  # noqa: S105 - placeholder marker, not a secret


def new_secret() -> str:
    # Hex keeps secrets safe inside connection strings and command lines.
    return secrets.token_hex(32)


def write_env_values(updates: dict[str, str], path: Path = ENV_FILE) -> None:
    """Update or append KEY=VALUE lines, keeping comments and order."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = dict(updates)
    out: list[str] = []
    for line in lines:
        key = (
            line.split("=", 1)[0].strip()
            if "=" in line and not line.lstrip().startswith("#")
            else None
        )
        if key is not None and key in remaining:
            out.append(f"{key}={remaining.pop(key)}")
        else:
            out.append(line)
    out.extend(f"{k}={v}" for k, v in remaining.items())
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def cmd_init_secrets(args: argparse.Namespace) -> int:
    """Create .env from .env.example, filling every CHANGE_ME with a per-device random secret.

    Idempotent: existing non-placeholder values are never replaced.
    """
    example = ROOT / ".env.example"
    template = read_env_file(example)
    created = not ENV_FILE.exists()
    if created:
        ENV_FILE.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    current = read_env_file()
    updates: dict[str, str] = {}
    for key, default in template.items():
        value = current.get(key)
        if value is None:
            value = default
            updates[key] = value
        if value.startswith(SECRET_PLACEHOLDER_PREFIX):
            updates[key] = new_secret()
    if updates:
        write_env_values(updates)
    if not IS_WINDOWS:
        os.chmod(ENV_FILE, 0o600)
    filled = sorted(k for k, v in updates.items() if v and k in template)
    print(f"{'created' if created else 'updated'} {ENV_FILE.name}: {len(filled)} value(s) set")
    for key in filled:
        print(f"  {key}")
    if read_env_file().get("FINWOVEN_DATA_MODE") != "synthetic":
        print("FINWOVEN_DATA_MODE must be 'synthetic'", file=sys.stderr)
        return 1
    return 0


def cmd_set_env(args: argparse.Namespace) -> int:
    if not args.key.startswith("FINWOVEN_"):
        print("only FINWOVEN_* keys can be set", file=sys.stderr)
        return 2
    if args.key == "FINWOVEN_DATA_MODE" and args.value != "synthetic":
        print("FINWOVEN_DATA_MODE must be 'synthetic'", file=sys.stderr)
        return 2
    write_env_values({args.key: args.value})
    print(f"set {args.key}")
    return 0


def cmd_get_env(args: argparse.Namespace) -> int:
    value = env_value(args.key)
    if value is None:
        return 1
    print(value)
    return 0


# --------------------------------------------------------------------------- service configuration

BEGIN_MARK = "# >>> finwoven managed block (dev.py configure-services) >>>"
END_MARK = "# <<< finwoven managed block <<<"


def replace_managed_block(text: str, block: str) -> str:
    start = text.find(BEGIN_MARK)
    end = text.find(END_MARK)
    managed = f"{BEGIN_MARK}\n{block.rstrip()}\n{END_MARK}\n"
    if start != -1 and end != -1:
        return text[:start] + managed + text[end + len(END_MARK) :].lstrip("\n")
    return text.rstrip("\n") + "\n\n" + managed


def render_template(name: str, values: dict[str, str]) -> str:
    text = (ROOT / "infra" / "local" / name).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    if "{{" in text:
        raise SystemExit(f"unrendered placeholder in {name}")
    return text


def service_values() -> dict[str, str]:
    keys = [
        "FINWOVEN_PG_PORT",
        "FINWOVEN_PG_SHARED_BUFFERS",
        "FINWOVEN_PG_WORK_MEM",
        "FINWOVEN_PG_MAX_CONNECTIONS",
        "FINWOVEN_NEO4J_HTTP_PORT",
        "FINWOVEN_NEO4J_BOLT_PORT",
        "FINWOVEN_NEO4J_HEAP",
        "FINWOVEN_NEO4J_PAGECACHE",
    ]
    example = read_env_file(ROOT / ".env.example")
    return {k: env_value(k, example.get(k)) or example[k] for k in keys}


def cmd_configure_services(args: argparse.Namespace) -> int:
    """Write localhost-only, memory-capped config for PostgreSQL and Neo4j (idempotent)."""
    values = service_values()
    if args.pg_conf or args.neo4j_conf:  # explicit flags: touch only what was named
        pg_conf_file, neo4j_conf = args.pg_conf, args.neo4j_conf
    else:
        pg_conf_file = env_value("FINWOVEN_PG_CONF")
        neo4j_conf = env_value("FINWOVEN_NEO4J_CONF")
    if not pg_conf_file and not neo4j_conf:
        print("set FINWOVEN_PG_CONF and/or FINWOVEN_NEO4J_CONF (or pass --pg-conf/--neo4j-conf)")
        return 2
    if pg_conf_file:
        path = Path(pg_conf_file)
        block = render_template("postgres/finwoven.conf.template", values)
        path.write_text(
            replace_managed_block(path.read_text(encoding="utf-8"), block), encoding="utf-8"
        )
        print(f"PostgreSQL config updated: {path}")
    if neo4j_conf:
        path = Path(neo4j_conf)
        block = render_template("neo4j/finwoven-neo4j.conf.template", values)
        original = path.read_text(encoding="utf-8")
        # Remove our keys from the vendor part so the managed block is the only definition.
        managed_keys = {
            line.split("=", 1)[0].strip()
            for line in block.splitlines()
            if "=" in line and not line.startswith("#")
        }
        kept = []
        in_block = False
        for line in original.splitlines():
            if line.startswith(BEGIN_MARK):
                in_block = True
            if not in_block and line.split("=", 1)[0].strip() in managed_keys:
                kept.append("#" + line + "  # overridden by finwoven managed block")
                continue
            kept.append(line)
            if line.startswith(END_MARK):
                in_block = False
        path.write_text(replace_managed_block("\n".join(kept) + "\n", block), encoding="utf-8")
        print(f"Neo4j config updated: {path}")
    return 0


# --------------------------------------------------------------------------- backend delegation


def backend_env() -> dict[str, str]:
    env = dict(os.environ)
    paths = [str(BACKEND), str(ROOT / "simulator")]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env.setdefault("PYTHONUTF8", "1")
    return env


def uv_run(args: list[str], *, cwd: Path = BACKEND, check: bool = False) -> int:
    uv = shutil.which("uv")
    if uv is None:
        print("uv not found on PATH; run the install script first", file=sys.stderr)
        return 127
    cmd = [uv, "run", "--project", str(BACKEND), "--locked", *args]
    proc = subprocess.run(cmd, cwd=cwd, env=backend_env(), check=False)
    if check and proc.returncode != 0:
        raise SystemExit(proc.returncode)
    return proc.returncode


def devtools(*args: str) -> int:
    return uv_run(["python", "-m", "app.devtools", *args])


def cmd_init_db(args: argparse.Namespace) -> int:
    extra = ["--skip-neo4j"] if args.skip_neo4j else []
    return devtools("init-db", *extra)


def cmd_migrate(args: argparse.Namespace) -> int:
    extra: list[str] = []
    if args.database:
        extra += ["--database", args.database]
    if args.skip_neo4j:
        extra.append("--skip-neo4j")
    return devtools("migrate", *extra)


def cmd_seed_users(args: argparse.Namespace) -> int:
    extra = ["--reset-passwords"] if args.reset_passwords else []
    return devtools("seed-users", *extra)


def cmd_token(args: argparse.Namespace) -> int:
    extra = ["--institution-id", args.institution_id, "--subject", args.subject]
    for scope in args.scope:
        extra += ["--scope", scope]
    extra += ["--minutes", str(args.minutes)]
    return devtools("token", *extra)


def run_processes(extra_env: dict[str, str] | None = None) -> int:
    """Run the API and the worker as two native processes until Ctrl+C."""
    uv = shutil.which("uv")
    if uv is None:
        print("uv not found on PATH", file=sys.stderr)
        return 127
    env = backend_env()
    env.update(extra_env or {})
    base = [uv, "run", "--project", str(BACKEND), "--locked", "python", "-m"]
    procs = [
        subprocess.Popen([*base, "app.serve"], cwd=BACKEND, env=env),
        subprocess.Popen([*base, "worker"], cwd=BACKEND, env=env),
    ]
    port = env_value("FINWOVEN_API_PORT", "8000")
    print(f"API on http://127.0.0.1:{port}  (Ctrl+C stops API and worker)")
    try:
        while all(p.poll() is None for p in procs):
            try:
                procs[0].wait(timeout=1)
            except subprocess.TimeoutExpired:
                continue
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
    codes = [p.returncode for p in procs]
    return 0 if all(c in (0, None, -15, 1) for c in codes) else 1


def cmd_seed(args: argparse.Namespace) -> int:
    code = uv_run(
        [
            "python",
            "-m",
            "finwoven_sim",
            "lifecycle",
            "--seed",
            str(args.seed),
            "--scale",
            args.scale,
        ]
    )
    if code != 0:
        return code
    if (env_value("FINWOVEN_FEATURE_WEALTH", "false") or "").lower() in {"1", "true", "yes"}:
        # Synthetic wealth fact-finds (Phase 5A), only when the wealth feature is on.
        code = uv_run(["python", "-m", "finwoven_sim", "wealth", "--seed", str(args.seed)])
        if code != 0:
            return code
        code = uv_run(["python", "-m", "finwoven_sim", "research", "--seed", str(args.seed)])
        if code != 0:
            return code
    # Link the demo RM and manager to the loaded RMs (customer scope); passwords unchanged.
    code = devtools("seed-users")
    if code == 0 and (env_value("FINWOVEN_FEATURE_WEALTH", "false") or "").lower() in {
        "1",
        "true",
        "yes",
    }:
        # Education journeys (5D) need the content and forms that seed-users adds.
        code = uv_run(["python", "-m", "finwoven_sim", "education", "--seed", str(args.seed)])
        if code == 0:
            # Broker records, prices and review cases (wealth tracking) need the targets' RM.
            code = uv_run(["python", "-m", "finwoven_sim", "tracking", "--seed", str(args.seed)])
    return code


def cmd_sim(args: argparse.Namespace) -> int:
    """Run one simulator step (python -m finwoven_sim ...) with the backend and simulator on
    the module path, e.g. `dev.py sim wealth --seed 42` or `dev.py sim research`."""
    return uv_run(["python", "-m", "finwoven_sim", *args.sim_args])


def cmd_ingest(args: argparse.Namespace) -> int:
    """Load landed source records into the canonical tables (idempotent)."""
    extra = ["--institution-id", args.institution_id] if args.institution_id else []
    return devtools("ingest", *extra)


def cmd_reconcile(args: argparse.Namespace) -> int:
    """Source reconciliation report (and injected-defect detection for simulated data)."""
    extra = ["--institution-id", args.institution_id] if args.institution_id else []
    return devtools("reconcile", *extra, *(["--json"] if args.json else []))


def cmd_llm_check(args: argparse.Namespace) -> int:
    """Check the optional model gateway with one tiny prompt (or list its models)."""
    return devtools("llm-check", *(["--models"] if args.models else []))


def cmd_bench(args: argparse.Namespace) -> int:
    """Mixed-load benchmark against a running API (runbook section 17). --setup first creates
    the synthetic benchmark RM users."""
    extra = ["--sessions", str(args.sessions)]
    if args.setup:
        return devtools("bench", "--setup", *extra)
    extra += ["--base-url", args.base_url, "--duration", str(args.duration)]
    extra += ["--think-ms", str(args.think_ms), "--probe-seconds", str(args.probe_seconds)]
    return devtools("bench", *extra, "--seed", str(args.seed), "--wait-idle", str(args.wait_idle))


def cmd_contracts(args: argparse.Namespace) -> int:
    """Source data contracts -> docs/contracts/contracts.schema.json (JSON Schema)."""
    return devtools("contracts", *(["--check"] if args.check else []))


def cmd_gen_client(args: argparse.Namespace) -> int:
    """OpenAPI spec from FastAPI -> typed client in apps/web/src/client (never hand-edited)."""
    code = devtools("openapi")
    if code != 0:
        return code
    npm_exe = npm()
    if npm_exe is None:
        print("npm not found", file=sys.stderr)
        return 127
    code = subprocess.run([npm_exe, "run", "gen-client"], cwd=WEB, check=False).returncode
    if code != 0 or not args.check:
        return code
    diff = subprocess.run(
        [
            "git",
            "diff",
            "--exit-code",
            "--stat",
            "--",
            "docs/api/openapi.json",
            "apps/web/src/client",
        ],
        cwd=ROOT,
        check=False,
    )
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--", "apps/web/src/client"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if diff.returncode != 0 or untracked:
        print("generated client is out of date: run dev.py gen-client and commit", file=sys.stderr)
        return 1
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    return run_processes()


def cmd_demo(args: argparse.Namespace) -> int:
    """Build the web app, then serve it from FastAPI (same origin, strict CSP; ADR-019)."""
    npm_exe = npm()
    if npm_exe is None:
        print("npm not found on PATH (install Node 26.14.0)", file=sys.stderr)
        return 127
    if not args.skip_build:
        if not (WEB / "node_modules").exists():
            code = subprocess.run(
                [npm_exe, "ci", "--no-audit", "--no-fund"], cwd=WEB, check=False
            ).returncode
            if code != 0:
                return code
        code = subprocess.run([npm_exe, "run", "build"], cwd=WEB, check=False).returncode
        if code != 0:
            return code
    return run_processes({"FINWOVEN_SERVE_WEB": "true"})


def cmd_graph_rebuild(args: argparse.Namespace) -> int:
    """Rebuild the Neo4j projection from PostgreSQL and compare counts (graph is derived data)."""
    extra = ["--institution-id", args.institution_id] if args.institution_id else []
    if args.all:
        extra = ["--all"]
    if args.check_only:
        extra.append("--check-only")
    return uv_run(["python", "-m", "worker.rebuild", *extra])


def cmd_backup(args: argparse.Namespace) -> int:
    """PostgreSQL dump (+ optional offline Neo4j dump) into var/backups/<UTC time>/, or with
    --prune-days N list (and with --yes delete) backups older than N days."""
    if args.prune_days is not None:
        return devtools(
            "backup", "--prune-days", str(args.prune_days), *(["--yes"] if args.yes else [])
        )
    extra = ["--with-neo4j"] if args.with_neo4j else []
    if args.out:
        extra += ["--out", args.out]
    return devtools("backup", *extra)


def cmd_drill(args: argparse.Namespace) -> int:
    """Timed restore drill: back up the dev database, restore it into a scratch database, compare
    every table's row count, drop the scratch database, report times (var/drill/)."""
    return devtools("drill", *(["--keep"] if args.keep else []))


def cmd_restore(args: argparse.Namespace) -> int:
    """Replace the dev database with a backup, migrate it, then load or rebuild the graph."""
    if not args.yes:
        print(
            "restore REPLACES everything in the dev database (and the graph) with the backup.\n"
            "Stop `dev.py run`/`demo`/`worker` first, then re-run with --yes.",
            file=sys.stderr,
        )
        return 2
    extra = ["--with-neo4j"] if args.with_neo4j else []
    if args.source:
        extra += ["--from", args.source]
    code = devtools("restore", *extra)
    if code != 0:
        return code
    if args.with_neo4j:
        print("graph loaded from the dump: start Neo4j, then run `dev.py migrate`")
        return 0
    code = devtools("migrate", "--skip-neo4j")
    if code != 0:
        return code
    if devtools("neo4j-running") != 0:
        print("Neo4j is not running: start it, then run `dev.py graph-rebuild --all`")
        return 0
    return uv_run(["python", "-m", "worker.rebuild", "--all"])


def cmd_reset_dev(args: argparse.Namespace) -> int:
    """Empty the dev database and graph, then recreate the demo users (synthetic data only)."""
    if not args.yes:
        print(
            "reset-dev DELETES all data in the dev database and the graph (synthetic data,\n"
            "regenerated by `seed`). Stop `run`/`demo`/`worker`, optionally `backup`, then\n"
            "re-run with --yes.",
            file=sys.stderr,
        )
        return 2
    code = devtools("reset-dev")
    if code != 0:
        return code
    return devtools("seed-users")


def cmd_worker(args: argparse.Namespace) -> int:
    return uv_run(["python", "-m", "worker"])


# --------------------------------------------------------------------------- test and verify


def pytest_args(extra: list[str]) -> list[str]:
    return ["pytest", "-c", str(BACKEND / "pyproject.toml"), *extra]


def cmd_test(args: argparse.Namespace) -> int:
    return uv_run(pytest_args(args.pytest_args))


def npm() -> str | None:
    return shutil.which("npm.cmd" if IS_WINDOWS else "npm") or shutil.which("npm")


def run_step(name: str, cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> bool:
    print(f"\n=== {name}: {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=cwd, env=env or backend_env(), check=False)
    print(f"=== {name}: {'PASS' if proc.returncode == 0 else f'FAIL ({proc.returncode})'}")
    return proc.returncode == 0


def verify_steps(ci: bool) -> list[tuple[str, list[str], Path, dict[str, str] | None]]:
    uv = shutil.which("uv") or "uv"
    run = [uv, "run", "--project", str(BACKEND), "--locked"]
    test_env = backend_env()
    test_env["FINWOVEN_TEST_REQUIRE_SERVICES"] = "1"
    steps: list[tuple[str, list[str], Path, dict[str, str] | None]] = [
        ("ruff check", [*run, "ruff", "check", "."], ROOT, None),
        ("ruff format", [*run, "ruff", "format", "--check", "."], ROOT, None),
        (
            "mypy --strict",
            [*run, "mypy", "app", "worker", "../simulator/finwoven_sim", "../scripts/dev.py"],
            BACKEND,
            None,
        ),
        ("import-linter", [*run, "lint-imports"], BACKEND, None),
        (
            "pytest + coverage",
            [*run, *pytest_args(["--cov", "--cov-report=term-missing:skip-covered", "-q"])],
            BACKEND,
            test_env,
        ),
    ]
    npm_exe = npm()
    if (WEB / "package.json").exists() and npm_exe:
        steps += [
            ("npm ci", [npm_exe, "ci", "--no-audit", "--no-fund"], WEB, None),
            ("eslint", [npm_exe, "run", "lint"], WEB, None),
            ("tsc", [npm_exe, "run", "typecheck"], WEB, None),
            ("vitest", [npm_exe, "run", "test"], WEB, None),
            (
                "data contracts are current",
                [*run, "python", str(ROOT / "scripts" / "dev.py"), "contracts", "--check"],
                ROOT,
                None,
            ),
            (
                "generated client is current",
                [*run, "python", str(ROOT / "scripts" / "dev.py"), "gen-client", "--check"],
                ROOT,
                None,
            ),
        ]
    steps.append(
        ("pip-audit", [*run, "python", str(ROOT / "scripts" / "audit_python.py")], BACKEND, None)
    )
    if (WEB / "package.json").exists() and npm_exe:
        steps.append(
            ("npm audit", [npm_exe, "audit", "--audit-level=high", "--omit=dev"], WEB, None)
        )
    return steps


def cmd_verify(args: argparse.Namespace) -> int:
    results: list[tuple[str, bool]] = []
    for name, cmd, cwd, env in verify_steps(args.ci):
        ok = run_step(name, cmd, cwd, env)
        results.append((name, ok))
        if not ok:
            break
    print("\n=== verify summary")
    for name, ok in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    return 0 if results and all(ok for _, ok in results) else 1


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

    p = sub.add_parser("init-secrets", help="create/complete .env with per-device random secrets")
    p.set_defaults(func=cmd_init_secrets)

    p = sub.add_parser("set-env", help="set one FINWOVEN_* value in .env")
    p.add_argument("key")
    p.add_argument("value")
    p.set_defaults(func=cmd_set_env)

    p = sub.add_parser("get-env", help="print one value from the environment or .env")
    p.add_argument("key")
    p.set_defaults(func=cmd_get_env)

    p = sub.add_parser("configure-services", help="write localhost-only, capped service config")
    p.add_argument("--pg-conf", help="postgresql.conf path (default FINWOVEN_PG_CONF)")
    p.add_argument("--neo4j-conf", help="neo4j.conf path (default FINWOVEN_NEO4J_CONF)")
    p.set_defaults(func=cmd_configure_services)

    p = sub.add_parser("init-db", help="create roles and databases (idempotent); check Neo4j login")
    p.add_argument("--skip-neo4j", action="store_true", help="only PostgreSQL")
    p.set_defaults(func=cmd_init_db)

    p = sub.add_parser("migrate", help="apply PostgreSQL (Alembic) and Neo4j migrations")
    p.add_argument("--database", help="PostgreSQL database (default FINWOVEN_PG_DB)")
    p.add_argument("--skip-neo4j", action="store_true")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("seed-users", help="one synthetic user per role (passwords in var/)")
    p.add_argument("--reset-passwords", action="store_true")
    p.set_defaults(func=cmd_seed_users)

    p = sub.add_parser("token", help="short-lived HS256 machine token (tests/machine clients)")
    p.add_argument("--institution-id", required=True)
    p.add_argument("--subject", default="local-machine-client")
    p.add_argument("--scope", action="append", default=[], help="e.g. customer:read")
    p.add_argument("--minutes", type=int, default=5)
    p.set_defaults(func=cmd_token)

    p = sub.add_parser(
        "seed",
        help="simulate synthetic source systems, land and load them (then the worker projects)",
    )
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--scale",
        choices=["tiny", "standard", "benchmark"],
        default="standard",
        help="tiny: 24 customers; standard: 1,000; benchmark: 10,000",
    )
    p.set_defaults(func=cmd_seed)

    p = sub.add_parser("ingest", help="load landed source records into canonical tables")
    p.add_argument("--institution-id", help="default: the demo institution")
    p.set_defaults(func=cmd_ingest)
    p = sub.add_parser("reconcile", help="reconcile canonical data against its sources")
    p.add_argument("--institution-id", help="default: the demo institution")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_reconcile)
    p = sub.add_parser(
        "llm-check", help="check the optional AI model gateway (one tiny prompt; key never shown)"
    )
    p.add_argument("--models", action="store_true", help="only list the gateway's model ids")
    p.set_defaults(func=cmd_llm_check)
    p = sub.add_parser("bench", help="mixed-load benchmark against a running API (synthetic data)")
    p.add_argument("--setup", action="store_true", help="create the synthetic benchmark RM users")
    p.add_argument("--base-url", default="http://127.0.0.1:8000")
    p.add_argument("--sessions", type=int, default=20, help="concurrent RM sessions")
    p.add_argument("--duration", type=int, default=300, help="seconds of load")
    p.add_argument("--think-ms", type=int, default=1000, help="mean pause between calls")
    p.add_argument(
        "--probe-seconds", type=int, default=15, help="projection probe interval (0 = off)"
    )
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--wait-idle", type=int, default=0, help="first wait up to N s for the projection backlog"
    )
    p.set_defaults(func=cmd_bench)
    p = sub.add_parser(
        "graph-rebuild", help="rebuild the Neo4j projection from PostgreSQL and check counts"
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--institution-id", help="default: the demo institution")
    g.add_argument("--all", action="store_true", help="every institution")
    p.add_argument("--check-only", action="store_true", help="compare counts without rebuilding")
    p.set_defaults(func=cmd_graph_rebuild)
    p = sub.add_parser("backup", help="back up PostgreSQL (and, offline, Neo4j) to var/backups")
    p.add_argument("--with-neo4j", action="store_true", help="also dump Neo4j (must be stopped)")
    p.add_argument("--out", help="folder (default var/backups/<UTC time>)")
    p.add_argument(
        "--prune-days", type=int, help="list backups older than N days instead (delete with --yes)"
    )
    p.add_argument("--yes", action="store_true", help="with --prune-days: delete them")
    p.set_defaults(func=cmd_backup)
    p = sub.add_parser("drill", help="timed restore drill into a scratch database")
    p.add_argument("--keep", action="store_true", help="keep the scratch database afterwards")
    p.set_defaults(func=cmd_drill)
    p = sub.add_parser("restore", help="replace the dev database with a backup (destructive)")
    p.add_argument("--from", dest="source", help="backup folder (default: the latest)")
    p.add_argument("--with-neo4j", action="store_true", help="load the Neo4j dump (stopped)")
    p.add_argument("--yes", action="store_true", help="confirm replacing the dev database")
    p.set_defaults(func=cmd_restore)
    p = sub.add_parser("reset-dev", help="empty the dev database and graph (destructive)")
    p.add_argument("--yes", action="store_true", help="confirm deleting all dev data")
    p.set_defaults(func=cmd_reset_dev)
    p = sub.add_parser("contracts", help="write the source data contracts as JSON Schema")
    p.add_argument("--check", action="store_true", help="fail if the committed schemas differ")
    p.set_defaults(func=cmd_contracts)

    p = sub.add_parser("gen-client", help="regenerate the OpenAPI spec and the web client")
    p.add_argument("--check", action="store_true", help="fail if the committed client differs")
    p.set_defaults(func=cmd_gen_client)

    p = sub.add_parser("run", help="run the API and the worker (development)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("demo", help="build the web app and serve it with the API and worker")
    p.add_argument("--skip-build", action="store_true", help="serve the existing apps/web/dist")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("worker", help="run only the outbox worker")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser(
        "sim",
        help="run one simulator step: wealth, research, education, lifecycle (args passed through)",
    )
    p.add_argument("sim_args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_sim)

    p = sub.add_parser("test", help="run pytest (extra args are passed through)")
    p.add_argument("pytest_args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_test)

    p = sub.add_parser("verify", help="every quality gate in order; stops at the first failure")
    p.add_argument("--ci", action="store_true", help="CI mode")
    p.set_defaults(func=cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
