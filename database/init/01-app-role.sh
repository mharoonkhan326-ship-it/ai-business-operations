#!/bin/sh
# Creates the non-superuser application role and the test database.
# Postgres superusers bypass row-level security, so the API must not use POSTGRES_USER.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c \
  "CREATE ROLE aiops_app LOGIN PASSWORD '${APP_DB_PASSWORD}'"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c \
  "GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO aiops_app"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c \
  "GRANT USAGE ON SCHEMA public TO aiops_app"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c \
  "ALTER DEFAULT PRIVILEGES FOR ROLE ${POSTGRES_USER} IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO aiops_app"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres -tc \
  "SELECT 1 FROM pg_database WHERE datname = 'aiops_test'" | grep -q 1 \
  || psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres -c \
  "CREATE DATABASE aiops_test"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname aiops_test -c \
  "GRANT CONNECT ON DATABASE aiops_test TO aiops_app"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname aiops_test -c \
  "GRANT USAGE ON SCHEMA public TO aiops_app"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname aiops_test -c \
  "ALTER DEFAULT PRIVILEGES FOR ROLE ${POSTGRES_USER} IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO aiops_app"
