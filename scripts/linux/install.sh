#!/usr/bin/env bash
# One-time Finwoven setup for Ubuntu 24.04 (uses sudo). Safe to re-run.
#   PostgreSQL 18 from the PGDG apt repository (postgresql.org/download/linux/ubuntu)
#   Neo4j Community 2026.10.2 from the Neo4j apt repository (debian.neo4j.com)
#   OpenJDK 21 JRE (Ubuntu archive), uv 0.13.13 (astral.sh), Python 3.14 (uv), Node 26.14.0 (nodejs.org, SHA-256 checked)
# Flags: --skip-uv --skip-node --skip-java --skip-postgres --skip-neo4j
set -euo pipefail

UV_VERSION=0.13.13
PYTHON_VERSION=3.14
NODE_VERSION=26.14.0
PG_MAJOR=18
NEO4J_VERSION=2026.10.2

SKIP_UV=0 SKIP_NODE=0 SKIP_JAVA=0 SKIP_PG=0 SKIP_NEO4J=0
for arg in "$@"; do
  case "$arg" in
    --skip-uv) SKIP_UV=1 ;; --skip-node) SKIP_NODE=1 ;; --skip-java) SKIP_JAVA=1 ;;
    --skip-postgres) SKIP_PG=1 ;; --skip-neo4j) SKIP_NEO4J=1 ;;
    *) echo "unknown flag $arg" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
step() { printf '==> %s\n' "$*"; }
dev() { uv run --project "$ROOT/backend" --no-sync python "$ROOT/scripts/dev.py" "$@"; }

if [[ $SKIP_UV -eq 0 ]]; then
  step "uv $UV_VERSION"
  if ! command -v uv >/dev/null || [[ "$(uv --version | awk '{print $2}')" != "$UV_VERSION" ]]; then
    curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" | sh
    export PATH="$HOME/.local/bin:$PATH"
  fi
fi
step "Python $PYTHON_VERSION (uv)"
uv python install "$PYTHON_VERSION"
uv sync --locked --project "$ROOT/backend"

step ".env (per-device secrets)"
dev init-secrets

if [[ $SKIP_NODE -eq 0 ]]; then
  step "Node.js $NODE_VERSION"
  if ! command -v node >/dev/null || [[ "$(node --version)" != "v$NODE_VERSION" ]]; then
    arch="$(uname -m)"; case "$arch" in x86_64) narch=x64 ;; aarch64) narch=arm64 ;; *) echo "unsupported $arch" >&2; exit 1 ;; esac
    tarball="node-v$NODE_VERSION-linux-$narch.tar.xz"
    tmp="$(mktemp -d)"
    curl -fsSL "https://nodejs.org/dist/v$NODE_VERSION/$tarball" -o "$tmp/$tarball"
    curl -fsSL "https://nodejs.org/dist/v$NODE_VERSION/SHASUMS256.txt" -o "$tmp/SHASUMS256.txt"
    (cd "$tmp" && grep " $tarball\$" SHASUMS256.txt | sha256sum -c -)
    sudo mkdir -p "/opt/node-v$NODE_VERSION"
    sudo tar -xJf "$tmp/$tarball" -C "/opt/node-v$NODE_VERSION" --strip-components=1
    sudo ln -sf "/opt/node-v$NODE_VERSION/bin/node" /usr/local/bin/node
    sudo ln -sf "/opt/node-v$NODE_VERSION/bin/npm" /usr/local/bin/npm
    sudo ln -sf "/opt/node-v$NODE_VERSION/bin/npx" /usr/local/bin/npx
    rm -rf "$tmp"
  fi
fi

if [[ $SKIP_JAVA -eq 0 ]]; then
  step "OpenJDK 21 JRE"
  sudo apt-get update -qq
  sudo apt-get install -y -qq openjdk-21-jre-headless
fi

if [[ $SKIP_PG -eq 0 ]]; then
  step "PostgreSQL $PG_MAJOR (PGDG)"
  if [[ ! -f /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh ]]; then
    sudo apt-get install -y -qq postgresql-common
  fi
  if [[ ! -f /etc/apt/sources.list.d/pgdg.sources && ! -f /etc/apt/sources.list.d/pgdg.list ]]; then
    sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
  fi
  sudo apt-get install -y -qq "postgresql-$PG_MAJOR" "postgresql-client-$PG_MAJOR"
  if ! pg_lsclusters -h | awk '{print $1" "$2}' | grep -q "^$PG_MAJOR main$"; then
    sudo pg_createcluster "$PG_MAJOR" main
  fi
  conf="/etc/postgresql/$PG_MAJOR/main/postgresql.conf"
  dev set-env FINWOVEN_PG_BIN "/usr/lib/postgresql/$PG_MAJOR/bin"
  dev set-env FINWOVEN_PG_CONF "$conf"
  # configure-services runs as the current user; edit a copy then install it as postgres.
  tmpconf="$(mktemp)"; sudo cat "$conf" > "$tmpconf"
  dev configure-services --pg-conf "$tmpconf"
  sudo install -o postgres -g postgres -m 0644 "$tmpconf" "$conf"; rm -f "$tmpconf"
  sudo systemctl restart "postgresql@$PG_MAJOR-main" || sudo pg_ctlcluster "$PG_MAJOR" main restart
  pw="$(dev get-env FINWOVEN_PG_SUPERUSER_PASSWORD)"
  port="$(dev get-env FINWOVEN_PG_PORT)"
  sudo -u postgres psql -p "$port" -v ON_ERROR_STOP=1 -q -v pw="$pw" <<'SQL'
ALTER ROLE postgres PASSWORD :'pw';
SQL
fi

if [[ $SKIP_NEO4J -eq 0 ]]; then
  step "Neo4j Community $NEO4J_VERSION (apt)"
  if [[ ! -f /etc/apt/keyrings/neotechnology.gpg ]]; then
    sudo install -d -m 0755 /etc/apt/keyrings
    curl -fsSL https://debian.neo4j.com/neotechnology.gpg.key | sudo gpg --dearmor -o /etc/apt/keyrings/neotechnology.gpg
  fi
  if [[ ! -f /etc/apt/sources.list.d/neo4j.list ]]; then
    echo 'deb [signed-by=/etc/apt/keyrings/neotechnology.gpg] https://debian.neo4j.com stable latest' \
      | sudo tee /etc/apt/sources.list.d/neo4j.list >/dev/null
  fi
  sudo apt-get update -qq
  sudo apt-get install -y -qq "neo4j=1:$NEO4J_VERSION"
  sudo apt-mark hold neo4j >/dev/null
  # Neo4j 2026.x needs Java 21. Machines (and CI runners) can have another JDK as the
  # system default, so point Neo4j at the Ubuntu OpenJDK 21 explicitly.
  java21_bin="$(dpkg -L openjdk-21-jre-headless 2>/dev/null | grep -E '/bin/java$' | head -n 1 || true)"
  if [[ -z "$java21_bin" ]]; then
    echo "OpenJDK 21 not found (installed with --skip-java?). Install openjdk-21-jre-headless." >&2
    exit 1
  fi
  NEO4J_JAVA_HOME="$(dirname "$(dirname "$(readlink -f "$java21_bin")")")"
  sudo mkdir -p /etc/systemd/system/neo4j.service.d
  printf '[Service]\nEnvironment=JAVA_HOME=%s\n' "$NEO4J_JAVA_HOME" \
    | sudo tee /etc/systemd/system/neo4j.service.d/finwoven-java.conf >/dev/null
  sudo systemctl daemon-reload
  dev set-env FINWOVEN_JAVA_HOME "$NEO4J_JAVA_HOME"
  conf=/etc/neo4j/neo4j.conf
  dev set-env FINWOVEN_NEO4J_HOME /usr/share/neo4j
  dev set-env FINWOVEN_NEO4J_CONF "$conf"
  tmpconf="$(mktemp)"; sudo cat "$conf" > "$tmpconf"
  dev configure-services --neo4j-conf "$tmpconf"
  sudo install -o neo4j -g neo4j -m 0640 "$tmpconf" "$conf"; rm -f "$tmpconf"
  if ! sudo test -f /var/lib/neo4j/data/dbms/auth.ini; then
    sudo -u neo4j env JAVA_HOME="$NEO4J_JAVA_HOME" neo4j-admin dbms set-initial-password "$(dev get-env FINWOVEN_NEO4J_PASSWORD)"
  fi
  sudo systemctl restart neo4j
fi

step "Done. Next: scripts/linux/start-services.sh, then dev.py doctor --require-services"
