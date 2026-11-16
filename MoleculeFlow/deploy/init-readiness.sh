#!/usr/bin/env bash
psql --no-psqlrc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set ON_ERROR_STOP=1 <<'SQL'
\getenv password MOLECULEFLOW_READINESS_PASSWORD
CREATE ROLE moleculeflow_readiness LOGIN PASSWORD :'password' CONNECTION LIMIT 8;
SQL
