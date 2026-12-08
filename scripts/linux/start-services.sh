#!/usr/bin/env bash
# Start local PostgreSQL 18 and Neo4j (idempotent) and wait for their ports.
set -euo pipefail
sudo systemctl start postgresql@18-main
sudo systemctl start neo4j
for port in 5432 7687; do
  for _ in $(seq 1 60); do
    if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then echo "127.0.0.1:$port ready"; break; fi
    sleep 2
  done
  (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null || { echo "port $port not ready" >&2; exit 1; }
done
