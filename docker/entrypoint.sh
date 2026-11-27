#!/bin/sh
# -----------------------------------------------------------------------------
# docker/entrypoint.sh
# -----------------------------------------------------------------------------
#
# Container start-up for the API image: migrate first, then serve.
#
#   1. apply pending Alembic migrations; `set -e` stops the container with a
#      non-zero exit if they fail, so the API never runs on an unmigrated schema
#   2. exec Uvicorn so it becomes PID 1 and receives SIGTERM from `docker stop`
#
# Uvicorn's access log is disabled: it would print raw query strings and client
# addresses. The app's request middleware logs method, route template, status
# and duration instead (no values).
# -----------------------------------------------------------------------------
set -eu

# 1.
alembic upgrade head

# 2.
exec uvicorn --factory backend.main:create_app --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log
