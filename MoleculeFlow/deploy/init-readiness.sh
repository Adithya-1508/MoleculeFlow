#!/usr/bin/env bash
psql --no-psqlrc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set ON_ERROR_STOP=1 <<'SQL'
\getenv password MOLECULEFLOW_READINESS_PASSWORD
CREATE ROLE moleculeflow_readiness LOGIN PASSWORD :'password' CONNECTION LIMIT 8;
CREATE ROLE moleculeflow_submission NOLOGIN CONNECTION LIMIT 8;
CREATE ROLE moleculeflow_artifact NOLOGIN CONNECTION LIMIT 8;
CREATE ROLE moleculeflow_reconciler NOLOGIN CONNECTION LIMIT 2;
CREATE ROLE moleculeflow_worker_api NOLOGIN CONNECTION LIMIT 8;
\getenv submission_password MOLECULEFLOW_SUBMISSION_PASSWORD
SELECT format('ALTER ROLE moleculeflow_submission LOGIN PASSWORD %L', :'submission_password')
WHERE :'submission_password' <> ''
\gexec
\getenv artifact_password MOLECULEFLOW_ARTIFACT_PASSWORD
SELECT format('ALTER ROLE moleculeflow_artifact LOGIN PASSWORD %L', :'artifact_password')
WHERE :'artifact_password' <> ''
\gexec
\getenv reconciler_password MOLECULEFLOW_RECONCILER_PASSWORD
SELECT format('ALTER ROLE moleculeflow_reconciler LOGIN PASSWORD %L', :'reconciler_password')
WHERE :'reconciler_password' <> ''
\gexec
\getenv worker_password MOLECULEFLOW_WORKER_API_PASSWORD
SELECT format('ALTER ROLE moleculeflow_worker_api LOGIN PASSWORD %L', :'worker_password')
WHERE :'worker_password' <> ''
\gexec
SQL
