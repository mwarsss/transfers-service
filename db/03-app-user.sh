#!/bin/sh
# Creates the login user the API connects as. Runs once, after schema.sql
# and seed.sql, when the PostgreSQL data volume is first initialised.
#
# The user only inherits the transfers_app group's privileges (see schema.sql).
# psql's :"name" and :'value' syntax quotes the identifier and the password,
# so neither can break out of the SQL statement.
set -eu

: "${APP_DB_USER:?APP_DB_USER must be set}"
: "${APP_DB_PASSWORD:?APP_DB_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_user="$APP_DB_USER" -v app_password="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE :"app_user" LOGIN PASSWORD :'app_password' IN ROLE transfers_app;
SQL
