#!/usr/bin/env bash
# Stop local Neo4j and PostgreSQL 18 (idempotent).
set -euo pipefail
sudo systemctl stop neo4j || true
sudo systemctl stop postgresql@18-main || true
echo stopped
