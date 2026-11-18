#!/usr/bin/env bash
psql --no-psqlrc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set ON_ERROR_STOP=1 <<'SQL'
\getenv password MOLECULEFLOW_READINESS_PASSWORD
CREATE ROLE moleculeflow_readiness LOGIN PASSWORD :'password' CONNECTION LIMIT 8;
CREATE ROLE moleculeflow_submission NOLOGIN CONNECTION LIMIT 8;
\getenv submission_password MOLECULEFLOW_SUBMISSION_PASSWORD
SELECT format('ALTER ROLE moleculeflow_submission LOGIN PASSWORD %L', :'submission_password')
WHERE :'submission_password' <> ''
\gexec
SQL
