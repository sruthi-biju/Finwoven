#!/usr/bin/env bash
# Start local PostgreSQL 18 and Neo4j (idempotent) and wait for their ports.
set -euo pipefail
sudo systemctl start postgresql@18-main
sudo systemctl start neo4j

probe() { timeout 2 bash -c "exec 3<>/dev/tcp/127.0.0.1/$1" 2>/dev/null; }

for port in 5432 7687; do
  ready=0
  for _ in $(seq 1 90); do
    if probe "$port"; then ready=1; echo "127.0.0.1:$port ready"; break; fi
    sleep 2
  done
  if [[ $ready -ne 1 ]]; then
    echo "port $port not ready after 180 s" >&2
    systemctl --no-pager status postgresql@18-main neo4j >&2 || true
    sudo journalctl --no-pager -u neo4j -n 80 >&2 || true
    exit 1
  fi
done
