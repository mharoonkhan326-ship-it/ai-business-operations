#!/bin/sh
# Write a PostgreSQL dump of the shop database. Store the file off this server.
set -eu
out="${1:-./backups/aiops-$(date -u +%Y%m%dT%H%M%SZ).dump}"
mkdir -p "$(dirname "$out")"
docker compose exec -T postgres pg_dump -U postgres -d aiops -Fc > "$out"
echo "$out"
