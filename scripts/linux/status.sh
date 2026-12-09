#!/usr/bin/env bash
# Show service state and which addresses the ports listen on.
systemctl is-active postgresql@18-main neo4j 2>/dev/null | paste -d' ' <(printf 'postgresql@18-main\nneo4j\n') -
ss -ltn '( sport = :5432 or sport = :7474 or sport = :7687 )' 2>/dev/null
