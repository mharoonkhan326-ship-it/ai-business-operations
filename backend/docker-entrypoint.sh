#!/bin/sh
set -e
# Docker Desktop mounts the engine socket as root:root mode 660; open it for
# the app user so OpenClaw can be reached via docker exec from this container.
if [ -S /var/run/docker.sock ]; then
  chmod 666 /var/run/docker.sock 2>/dev/null || true
fi
# Local Compose runs migrations in a separate service. Render sets this on the API only.
if [ "$RUN_MIGRATIONS" = "true" ]; then
  runuser -u appuser -- alembic upgrade head
fi
exec runuser -u appuser -- "$@"
