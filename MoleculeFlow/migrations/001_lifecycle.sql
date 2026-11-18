CREATE SCHEMA moleculeflow;

CREATE TABLE moleculeflow.tenants (
    id uuid PRIMARY KEY,
    active boolean NOT NULL DEFAULT true,
    max_outstanding_jobs integer NOT NULL DEFAULT 100 CHECK (max_outstanding_jobs >= 0),
    max_artifact_bytes bigint NOT NULL DEFAULT 536870912 CHECK (max_artifact_bytes >= 0)
);

CREATE TABLE moleculeflow.models (
    id uuid PRIMARY KEY,
    model_id text NOT NULL CHECK (length(model_id) BETWEEN 1 AND 128),
    model_sha256 text NOT NULL CHECK (model_sha256 ~ '^[a-f0-9]{64}$'),
    adapter_id text NOT NULL CHECK (length(adapter_id) BETWEEN 1 AND 128),
    adapter_sha256 text NOT NULL CHECK (adapter_sha256 ~ '^[a-f0-9]{64}$'),
    config_schema_id text NOT NULL CHECK (length(config_schema_id) BETWEEN 1 AND 128),
    resources jsonb NOT NULL CHECK (jsonb_typeof(resources) = 'object'),
    manifest jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(manifest) = 'object'),
    allowed_media_types text[] NOT NULL DEFAULT ARRAY['application/octet-stream']::text[],
    max_input_bytes bigint NOT NULL DEFAULT 67108864 CHECK (max_input_bytes BETWEEN 0 AND 67108864),
    max_runtime_seconds integer NOT NULL CHECK (max_runtime_seconds BETWEEN 1 AND 86400),
    enabled boolean NOT NULL DEFAULT true,
    UNIQUE (id, model_sha256),
    UNIQUE (model_id, model_sha256)
);

CREATE TABLE moleculeflow.artifacts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES moleculeflow.tenants (id),
    purpose text NOT NULL CHECK (purpose IN ('INPUT', 'CANDIDATE', 'PUBLISHED')),
    sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes BETWEEN 0 AND 9007199254740991),
    media_type text NOT NULL CHECK (length(media_type) BETWEEN 1 AND 128),
    storage_key text NOT NULL CHECK (storage_key ~ '^[A-Za-z0-9_-]{1,128}$'),
    object_version text,
    attempt_id uuid,
    state text NOT NULL CHECK (state IN ('RESERVED', 'VERIFIED', 'TOMBSTONED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    verified_at timestamptz,
    CHECK (state <> 'VERIFIED' OR verified_at IS NOT NULL),
    UNIQUE NULLS NOT DISTINCT (storage_key, object_version),
    UNIQUE (tenant_id, id)
);

CREATE INDEX artifacts_cleanup ON moleculeflow.artifacts (state, created_at);

CREATE TABLE moleculeflow.jobs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES moleculeflow.tenants (id),
    model_version_id uuid NOT NULL,
    model_sha256 text NOT NULL,
    manifest_version integer NOT NULL CHECK (manifest_version = 1),
    manifest_bytes bytea NOT NULL CHECK (octet_length(manifest_bytes) BETWEEN 2 AND 264192),
    manifest_sha256 text NOT NULL CHECK (manifest_sha256 = encode(sha256(manifest_bytes), 'hex')),
    state text NOT NULL DEFAULT 'QUEUED' CHECK (state IN (
        'QUEUED', 'RUNNING', 'RETRY_WAIT', 'SUCCEEDED', 'FAILED', 'CANCELLED'
    )),
    priority integer NOT NULL CHECK (priority BETWEEN 0 AND 3),
    deadline_at timestamptz,
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    fence bigint NOT NULL DEFAULT 0 CHECK (fence >= 0),
    current_attempt_id uuid,
    max_runtime_seconds integer NOT NULL CHECK (max_runtime_seconds BETWEEN 1 AND 86400),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    terminal_at timestamptz,
    attempt_count bigint NOT NULL DEFAULT 0 CHECK (attempt_count BETWEEN 0 AND 9007199254740991),
    cleanup_pending boolean NOT NULL DEFAULT false,
    failure_code text,
    CHECK ((terminal_at IS NOT NULL) = (state IN ('SUCCEEDED', 'FAILED', 'CANCELLED'))),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (model_version_id, model_sha256) REFERENCES moleculeflow.models (id, model_sha256)
);

CREATE INDEX jobs_eligible ON moleculeflow.jobs (available_at, priority DESC, id)
    WHERE state IN ('QUEUED', 'RETRY_WAIT');
CREATE INDEX jobs_tenant_listing ON moleculeflow.jobs (tenant_id, created_at DESC, id DESC);
CREATE INDEX jobs_outstanding ON moleculeflow.jobs (tenant_id)
    WHERE terminal_at IS NULL;

CREATE TABLE moleculeflow.job_inputs (
    job_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal BETWEEN 0 AND 31),
    artifact_id uuid NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    PRIMARY KEY (job_id, ordinal),
    FOREIGN KEY (tenant_id, job_id) REFERENCES moleculeflow.jobs (tenant_id, id),
    FOREIGN KEY (tenant_id, artifact_id) REFERENCES moleculeflow.artifacts (tenant_id, id)
);

CREATE INDEX job_inputs_artifact ON moleculeflow.job_inputs (tenant_id, artifact_id);

CREATE TABLE moleculeflow.submission_keys (
    tenant_id uuid NOT NULL,
    endpoint_major integer NOT NULL CHECK (endpoint_major = 1),
    key text NOT NULL CHECK (length(key) BETWEEN 1 AND 128 AND key COLLATE "C" ~ '^[!-~]+$'),
    request_hash text NOT NULL CHECK (request_hash ~ '^[a-f0-9]{64}$'),
    job_id uuid NOT NULL UNIQUE,
    model_max_runtime_seconds integer NOT NULL CHECK (model_max_runtime_seconds BETWEEN 1 AND 86400),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, endpoint_major, key),
    FOREIGN KEY (tenant_id, job_id) REFERENCES moleculeflow.jobs (tenant_id, id)
);

CREATE TABLE moleculeflow.events (
    id uuid PRIMARY KEY,
    job_id uuid NOT NULL REFERENCES moleculeflow.jobs (id),
    event_seq bigint NOT NULL CHECK (event_seq > 0),
    type text NOT NULL CHECK (type IN (
        'JOB_ACCEPTED', 'ATTEMPT_CLAIMED', 'LEASE_RENEWED', 'LEASE_EXPIRED',
        'ATTEMPT_FAILED', 'RETRY_ELIGIBLE', 'JOB_CANCELLED', 'RESULT_COMMITTED', 'JOB_FAILED'
    )),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempt_id uuid,
    reason text,
    metadata jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(metadata) = 'object'),
    UNIQUE (job_id, event_seq)
);

CREATE FUNCTION moleculeflow.keep_submission_manifest() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.manifest_version, NEW.manifest_bytes, NEW.manifest_sha256) IS DISTINCT FROM
       (OLD.manifest_version, OLD.manifest_bytes, OLD.manifest_sha256) THEN
        RAISE EXCEPTION 'submission manifest is immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER keep_submission_manifest BEFORE UPDATE ON moleculeflow.jobs
    FOR EACH ROW EXECUTE FUNCTION moleculeflow.keep_submission_manifest();

-- Row locks require update privileges. Only these narrow routines run as owner.
CREATE FUNCTION moleculeflow.lock_tenant(tenant uuid) RETURNS SETOF moleculeflow.tenants
    LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT * FROM moleculeflow.tenants WHERE id = tenant FOR NO KEY UPDATE
$$;

CREATE FUNCTION moleculeflow.lock_model(version_id uuid) RETURNS SETOF moleculeflow.models
    LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT * FROM moleculeflow.models WHERE id = version_id FOR SHARE
$$;

CREATE FUNCTION moleculeflow.lock_inputs(tenant uuid, ids uuid[]) RETURNS SETOF moleculeflow.artifacts
    LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT * FROM moleculeflow.artifacts WHERE tenant_id = tenant AND id = ANY(ids)
    ORDER BY id FOR SHARE
$$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA moleculeflow FROM PUBLIC;
GRANT USAGE ON SCHEMA moleculeflow TO moleculeflow_submission;
GRANT USAGE ON SCHEMA moleculeflow_meta TO moleculeflow_submission;
GRANT SELECT ON moleculeflow_meta.schema_migrations TO moleculeflow_submission;
GRANT SELECT ON moleculeflow.models, moleculeflow.artifacts TO moleculeflow_submission;
GRANT SELECT, INSERT ON moleculeflow.jobs, moleculeflow.submission_keys TO moleculeflow_submission;
GRANT INSERT ON moleculeflow.job_inputs, moleculeflow.events TO moleculeflow_submission;
GRANT EXECUTE ON FUNCTION moleculeflow.lock_tenant(uuid), moleculeflow.lock_model(uuid),
    moleculeflow.lock_inputs(uuid, uuid[]) TO moleculeflow_submission;
