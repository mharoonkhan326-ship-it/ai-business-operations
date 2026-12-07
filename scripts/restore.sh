#!/bin/sh
# Replace the shop database from a dump made by backup.sh.
# Stop the API first: docker compose stop backend worker beat
set -eu
file="${1:?Pass the dump file path}"
if [ "${RESTORE_CONFIRM:-}" != "yes" ]; then
  echo "This replaces the aiops database. Re-run with RESTORE_CONFIRM=yes."
  exit 1
fi
docker compose exec -T postgres pg_restore -U postgres -d aiops --clean --if-exists --no-owner < "$file"
echo "Restored $file"
