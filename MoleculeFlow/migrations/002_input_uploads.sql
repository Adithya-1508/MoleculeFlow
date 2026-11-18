CREATE TABLE moleculeflow.input_uploads (
    artifact_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    endpoint_major integer NOT NULL DEFAULT 1 CHECK (endpoint_major = 1),
    key text NOT NULL CHECK (length(key) BETWEEN 1 AND 128 AND key COLLATE "C" ~ '^[!-~]+$'),
    writer_deadline timestamptz NOT NULL,
    reclaim_after timestamptz NOT NULL CHECK (reclaim_after >= writer_deadline + interval '24 hours'),
    superseded_at timestamptz,
    tombstoned_at timestamptz,
    reclaimed_at timestamptz,
    CHECK (superseded_at IS NULL OR tombstoned_at IS NOT NULL),
    CHECK (reclaimed_at IS NULL OR (tombstoned_at IS NOT NULL AND reclaimed_at >= reclaim_after)),
    FOREIGN KEY (tenant_id, artifact_id) REFERENCES moleculeflow.artifacts (tenant_id, id)
);

CREATE UNIQUE INDEX input_uploads_current_key
    ON moleculeflow.input_uploads (tenant_id, endpoint_major, key) WHERE superseded_at IS NULL;
CREATE INDEX input_uploads_expiry
    ON moleculeflow.input_uploads (writer_deadline, artifact_id) WHERE reclaimed_at IS NULL;
CREATE INDEX input_uploads_reclamation
    ON moleculeflow.input_uploads (reclaim_after, artifact_id)
    WHERE tombstoned_at IS NOT NULL AND reclaimed_at IS NULL;

GRANT USAGE ON SCHEMA moleculeflow, moleculeflow_meta TO moleculeflow_artifact;
GRANT SELECT ON moleculeflow_meta.schema_migrations TO moleculeflow_artifact;
GRANT SELECT ON moleculeflow.artifacts, moleculeflow.input_uploads TO moleculeflow_artifact;
GRANT SELECT (id, active) ON moleculeflow.tenants TO moleculeflow_artifact;
GRANT SELECT (tenant_id, artifact_id) ON moleculeflow.job_inputs TO moleculeflow_artifact;
GRANT INSERT ON moleculeflow.artifacts, moleculeflow.input_uploads TO moleculeflow_artifact;
GRANT UPDATE (sha256, size_bytes, state, verified_at)
    ON moleculeflow.artifacts TO moleculeflow_artifact;
GRANT UPDATE (superseded_at, tombstoned_at, reclaimed_at)
    ON moleculeflow.input_uploads TO moleculeflow_artifact;
GRANT EXECUTE ON FUNCTION moleculeflow.lock_tenant(uuid) TO moleculeflow_artifact;
