#!/bin/bash
# Create the role the API connects as, with a password that is never a
# literal in this repository.
#
# WHY A SHELL SCRIPT AND NOT SQL. Files in /docker-entrypoint-initdb.d run in
# filename order, and .sql files there cannot read the environment — so a
# password in 04_security.sql is a password in git. This runs first, reads
# MINEWATCH_APP_PASSWORD, and creates the role; 04_security.sql then only
# grants to it and refuses to proceed if it is missing.
#
# THE ROLE IS NOT THE OWNER, and that is the entire point. Row-level security
# does not apply to a table's owner, so an API connecting as POSTGRES_USER
# would read every district while every policy in 04_security.sql still looked
# correct. data/check_security.py asserts this first.
#
# Idempotent: ALTER on an existing role, so a restart rotates the password
# rather than failing.
set -euo pipefail

APP_USER="${MINEWATCH_APP_USER:-minewatch_app}"
APP_PASSWORD="${MINEWATCH_APP_PASSWORD:-app}"

if [ "$APP_PASSWORD" = "app" ]; then
    # Loud, not fatal: the laptop path in START-HERE.md depends on this
    # default working. `python data/check_secrets.py --production` is what
    # turns it into a failure where it matters.
    echo "NOTICE: MINEWATCH_APP_PASSWORD is the prototype value 'app'." >&2
    echo "        Set it in .env before this is reachable from anything" >&2
    echo "        but localhost. See coalfield-platform/.env.example." >&2
fi

# `\gexec` runs each row of the result as a statement. The interpolation has
# to happen OUT HERE: psql does not substitute :'var' inside a dollar-quoted
# $$ ... $$ block -- it hands the block to the server verbatim, and the server
# reports `syntax error at or near ":"`. A DO block was the obvious way to
# write this and it cannot work.
#
# format() with %I and %L quotes the identifier and the literal properly, so a
# password containing a quote is a password rather than a syntax error or an
# injection.
psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" \
     --dbname "${POSTGRES_DB:-postgres}" \
     -v app_user="$APP_USER" \
     -v app_password="$APP_PASSWORD" <<'SQL'
SELECT format(
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
         THEN 'ALTER ROLE %I LOGIN PASSWORD %L'
         ELSE 'CREATE ROLE %I LOGIN PASSWORD %L'
    END, :'app_user', :'app_password')
\gexec
SQL

echo "role $APP_USER ready"
