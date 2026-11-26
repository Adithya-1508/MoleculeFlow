ALTER TABLE moleculeflow.tenants
    ADD COLUMN max_active_slots integer NOT NULL DEFAULT 1 CHECK (max_active_slots >= 0);

CREATE TABLE moleculeflow.worker_pool_tenants (
    pool text NOT NULL CHECK (length(pool) BETWEEN 1 AND 128),
    tenant_id uuid NOT NULL REFERENCES moleculeflow.tenants (id),
    PRIMARY KEY (pool, tenant_id)
);

CREATE TABLE moleculeflow.worker_slots (
    slot_id uuid PRIMARY KEY,
    worker_id uuid NOT NULL UNIQUE,
    pool text NOT NULL CHECK (length(pool) BETWEEN 1 AND 128),
    credential_sha256 bytea NOT NULL UNIQUE CHECK (octet_length(credential_sha256) = 32),
    runtime_sha256 text NOT NULL CHECK (runtime_sha256 ~ '^[a-f0-9]{64}$'),
    cpu_millicores integer NOT NULL CHECK (cpu_millicores BETWEEN 1 AND 128000),
    memory_bytes bigint NOT NULL CHECK (memory_bytes BETWEEN 1 AND 9007199254740991),
    active boolean NOT NULL DEFAULT true,
    current_session_id uuid,
    worker_epoch bigint NOT NULL DEFAULT 0 CHECK (worker_epoch >= 0),
    slot_state text NOT NULL DEFAULT 'IDLE'
        CHECK (slot_state IN ('IDLE', 'BUSY', 'QUARANTINED', 'DRAINING')),
    occupant_generation bigint NOT NULL DEFAULT 0 CHECK (occupant_generation >= 0),
    occupant_attempt_id uuid,
    CHECK ((worker_epoch = 0) = (current_session_id IS NULL)),
    CHECK (slot_state <> 'IDLE' OR occupant_attempt_id IS NULL),
    CHECK (slot_state NOT IN ('BUSY', 'QUARANTINED') OR occupant_attempt_id IS NOT NULL),
    CHECK (occupant_attempt_id IS NULL OR occupant_generation > 0),
    UNIQUE (slot_id, worker_id)
);

CREATE TABLE moleculeflow.worker_models (
    worker_id uuid NOT NULL REFERENCES moleculeflow.worker_slots (worker_id),
    model_version_id uuid NOT NULL REFERENCES moleculeflow.models (id),
    PRIMARY KEY (worker_id, model_version_id)
);

CREATE TABLE moleculeflow.worker_sessions (
    session_id uuid PRIMARY KEY,
    worker_id uuid NOT NULL REFERENCES moleculeflow.worker_slots (worker_id),
    worker_epoch bigint NOT NULL CHECK (worker_epoch > 0),
    boot_id uuid NOT NULL,
    profile jsonb NOT NULL CHECK (jsonb_typeof(profile) = 'object'),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (worker_id, boot_id),
    UNIQUE (worker_id, worker_epoch),
    UNIQUE (worker_id, session_id)
);

ALTER TABLE moleculeflow.worker_slots ADD CONSTRAINT worker_current_session
    FOREIGN KEY (worker_id, current_session_id)
    REFERENCES moleculeflow.worker_sessions (worker_id, session_id);

CREATE TABLE moleculeflow.attempts (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL,
    attempt_no bigint NOT NULL CHECK (attempt_no BETWEEN 1 AND 3),
    fence bigint NOT NULL CHECK (fence > 0),
    worker_id uuid NOT NULL,
    session_id uuid NOT NULL,
    slot_id uuid NOT NULL,
    occupant_generation bigint NOT NULL CHECK (occupant_generation > 0),
    started_at timestamptz NOT NULL,
    lease_expires_at timestamptz NOT NULL,
    attempt_deadline_at timestamptz NOT NULL,
    ended_at timestamptz,
    manifest_bytes bytea NOT NULL CHECK (octet_length(manifest_bytes) BETWEEN 2 AND 300000),
    manifest_sha256 text NOT NULL CHECK (manifest_sha256 = encode(sha256(manifest_bytes), 'hex')),
    CHECK (started_at < lease_expires_at AND lease_expires_at <= attempt_deadline_at),
    CHECK (ended_at IS NULL OR ended_at >= started_at),
    FOREIGN KEY (tenant_id, job_id) REFERENCES moleculeflow.jobs (tenant_id, id),
    FOREIGN KEY (worker_id, session_id)
        REFERENCES moleculeflow.worker_sessions (worker_id, session_id),
    FOREIGN KEY (slot_id, worker_id) REFERENCES moleculeflow.worker_slots (slot_id, worker_id),
    UNIQUE (tenant_id, job_id, id),
    UNIQUE (worker_id, session_id, id),
    UNIQUE (job_id, attempt_no),
    UNIQUE (job_id, fence),
    UNIQUE (slot_id, occupant_generation),
    UNIQUE (slot_id, occupant_generation, id)
);

CREATE UNIQUE INDEX attempts_one_live_per_job ON moleculeflow.attempts (job_id)
    WHERE ended_at IS NULL;
CREATE INDEX attempts_tenant_active ON moleculeflow.attempts (tenant_id)
    WHERE ended_at IS NULL;

ALTER TABLE moleculeflow.worker_slots ADD CONSTRAINT worker_current_occupant
    FOREIGN KEY (slot_id, occupant_generation, occupant_attempt_id)
    REFERENCES moleculeflow.attempts (slot_id, occupant_generation, id);
ALTER TABLE moleculeflow.jobs ADD CONSTRAINT jobs_current_attempt
    FOREIGN KEY (tenant_id, id, current_attempt_id)
    REFERENCES moleculeflow.attempts (tenant_id, job_id, id);

CREATE TABLE moleculeflow.claim_receipts (
    worker_id uuid NOT NULL,
    request_id uuid NOT NULL,
    session_id uuid NOT NULL,
    max_jobs integer NOT NULL CHECK (max_jobs BETWEEN 1 AND 8),
    attempt_id uuid UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (worker_id, request_id),
    FOREIGN KEY (worker_id, session_id)
        REFERENCES moleculeflow.worker_sessions (worker_id, session_id),
    FOREIGN KEY (worker_id, session_id, attempt_id)
        REFERENCES moleculeflow.attempts (worker_id, session_id, id)
);

CREATE FUNCTION moleculeflow.lock_claim_job(p_worker uuid, p_tenant uuid, p_jobs uuid[])
RETURNS TABLE (id uuid, fence bigint, attempt_count bigint, manifest_bytes bytea)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT j.id, j.fence, j.attempt_count, j.manifest_bytes
    FROM moleculeflow.jobs j
    JOIN moleculeflow.worker_slots s ON s.worker_id = p_worker AND s.active
    JOIN moleculeflow.worker_pool_tenants p ON p.pool = s.pool AND p.tenant_id = j.tenant_id
    JOIN moleculeflow.worker_models m
        ON m.worker_id = p_worker AND m.model_version_id = j.model_version_id
    WHERE j.tenant_id = p_tenant AND j.id = ANY(p_jobs)
      AND j.state = 'QUEUED' AND j.current_attempt_id IS NULL
      AND j.available_at <= clock_timestamp() AND j.attempt_count < 3
      AND j.created_at > clock_timestamp() - interval '24 hours'
    ORDER BY j.available_at, j.id
    LIMIT 1 FOR UPDATE OF j SKIP LOCKED FOR SHARE OF p, m SKIP LOCKED
$$;

CREATE FUNCTION moleculeflow.lock_claim_inputs(p_tenant uuid, p_job uuid)
RETURNS TABLE (id uuid, sha256 text, size_bytes bigint, media_type text, created_at timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    WITH locked AS MATERIALIZED (
        SELECT a.id, a.sha256, a.size_bytes, a.media_type, a.created_at
        FROM moleculeflow.artifacts a
        WHERE a.tenant_id = p_tenant AND a.purpose = 'INPUT' AND a.state = 'VERIFIED'
          AND EXISTS (
              SELECT 1 FROM moleculeflow.job_inputs i
              WHERE i.tenant_id = p_tenant AND i.job_id = p_job AND i.artifact_id = a.id
          )
        ORDER BY a.id FOR SHARE OF a
    )
    SELECT a.id, i.sha256, a.size_bytes, a.media_type, a.created_at
    FROM moleculeflow.job_inputs i JOIN locked a ON a.id = i.artifact_id
    WHERE i.tenant_id = p_tenant AND i.job_id = p_job
      AND a.sha256 = i.sha256
    ORDER BY i.ordinal
$$;

CREATE FUNCTION moleculeflow.advance_worker_claim(p_attempt uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    grant_row moleculeflow.attempts%ROWTYPE;
BEGIN
    IF NOT pg_try_advisory_xact_lock_shared(5579797646051470437) THEN
        RAISE EXCEPTION 'migration in progress' USING ERRCODE = 'lock_not_available';
    END IF;
    IF current_setting('fsync') <> 'on' OR current_setting('synchronous_commit') <> 'on' THEN
        RAISE EXCEPTION 'durable claim requires fsync and synchronous commit';
    END IF;

    SELECT * INTO STRICT grant_row FROM moleculeflow.attempts WHERE id = p_attempt;
    UPDATE moleculeflow.jobs j
        SET state = 'RUNNING', current_attempt_id = p_attempt, fence = grant_row.fence,
            attempt_count = grant_row.attempt_no, updated_at = grant_row.started_at
        WHERE j.id = grant_row.job_id AND j.tenant_id = grant_row.tenant_id
          AND j.state = 'QUEUED' AND j.current_attempt_id IS NULL
          AND j.fence = grant_row.fence - 1 AND j.attempt_count = grant_row.attempt_no - 1
          AND j.available_at <= grant_row.started_at AND grant_row.ended_at IS NULL
          AND grant_row.lease_expires_at > clock_timestamp()
          AND EXISTS (
              SELECT 1 FROM moleculeflow.worker_slots s
              JOIN moleculeflow.worker_pool_tenants p
                  ON p.pool = s.pool AND p.tenant_id = j.tenant_id
              JOIN moleculeflow.worker_models m
                  ON m.worker_id = s.worker_id AND m.model_version_id = j.model_version_id
              WHERE s.slot_id = grant_row.slot_id AND s.active AND s.slot_state = 'BUSY'
                AND s.worker_id = grant_row.worker_id
                AND s.current_session_id = grant_row.session_id
                AND s.occupant_attempt_id = grant_row.id
                AND s.occupant_generation = grant_row.occupant_generation
          );
    IF NOT FOUND THEN
        RAISE EXCEPTION 'claim transition no longer authorized';
    END IF;

    INSERT INTO moleculeflow.events (id, job_id, event_seq, type, occurred_at, attempt_id, metadata)
        SELECT gen_random_uuid(), grant_row.job_id, coalesce(max(event_seq), 0) + 1,
            'ATTEMPT_CLAIMED', grant_row.started_at, grant_row.id,
            jsonb_build_object('fence', grant_row.fence::text,
                'worker_session_id', grant_row.session_id,
                'slot_id', grant_row.slot_id,
                'occupant_generation', grant_row.occupant_generation::text)
        FROM moleculeflow.events WHERE job_id = grant_row.job_id;
END;
$$;

REVOKE ALL ON FUNCTION moleculeflow.lock_claim_job(uuid, uuid, uuid[]),
    moleculeflow.lock_claim_inputs(uuid, uuid), moleculeflow.advance_worker_claim(uuid)
    FROM PUBLIC;
GRANT USAGE ON SCHEMA moleculeflow, moleculeflow_meta TO moleculeflow_worker_api;
GRANT SELECT ON moleculeflow_meta.schema_migrations TO moleculeflow_worker_api;
GRANT SELECT ON moleculeflow.worker_slots, moleculeflow.worker_sessions,
    moleculeflow.worker_pool_tenants, moleculeflow.worker_models, moleculeflow.attempts,
    moleculeflow.claim_receipts TO moleculeflow_worker_api;
GRANT UPDATE (current_session_id, worker_epoch, slot_state, occupant_generation, occupant_attempt_id)
    ON moleculeflow.worker_slots TO moleculeflow_worker_api;
GRANT INSERT ON moleculeflow.worker_sessions, moleculeflow.attempts, moleculeflow.claim_receipts
    TO moleculeflow_worker_api;
GRANT SELECT (id, active, max_active_slots) ON moleculeflow.tenants TO moleculeflow_worker_api;
GRANT SELECT (id, tenant_id, state, current_attempt_id, available_at, created_at, attempt_count,
    model_version_id, manifest_bytes, fence) ON moleculeflow.jobs TO moleculeflow_worker_api;
GRANT EXECUTE ON FUNCTION moleculeflow.lock_tenant(uuid),
    moleculeflow.lock_claim_job(uuid, uuid, uuid[]), moleculeflow.lock_claim_inputs(uuid, uuid),
    moleculeflow.advance_worker_claim(uuid) TO moleculeflow_worker_api;
