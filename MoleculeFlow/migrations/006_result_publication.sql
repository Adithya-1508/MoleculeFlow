CREATE TABLE moleculeflow.results (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL UNIQUE,
    attempt_id uuid NOT NULL,
    manifest_bytes bytea NOT NULL CHECK (octet_length(manifest_bytes) BETWEEN 2 AND 262144),
    manifest_sha256 text NOT NULL
        CHECK (manifest_sha256 = encode(sha256(manifest_bytes), 'hex')),
    committed_at timestamptz NOT NULL,
    UNIQUE (tenant_id, job_id, id),
    FOREIGN KEY (tenant_id, job_id, attempt_id)
        REFERENCES moleculeflow.attempts (tenant_id, job_id, id)
);

CREATE TABLE moleculeflow.result_outputs (
    result_id uuid NOT NULL REFERENCES moleculeflow.results (id),
    tenant_id uuid NOT NULL,
    name text NOT NULL CHECK (name ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$'),
    artifact_id uuid NOT NULL UNIQUE,
    sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    media_type text NOT NULL CHECK (length(media_type) BETWEEN 1 AND 128),
    PRIMARY KEY (result_id, name),
    FOREIGN KEY (tenant_id, artifact_id) REFERENCES moleculeflow.artifacts (tenant_id, id)
);

-- The supervisor attests only that its child process group is empty.
-- A setsid escape or device state is outside this attestation's scope.
CREATE TABLE moleculeflow.cleanup_attestations (
    slot_id uuid NOT NULL,
    occupant_generation bigint NOT NULL CHECK (occupant_generation > 0),
    session_id uuid NOT NULL,
    attempt_ids uuid[] NOT NULL CHECK (cardinality(attempt_ids) BETWEEN 1 AND 8),
    attestation_scope text NOT NULL CHECK (attestation_scope = 'process_group'),
    attested_at timestamptz NOT NULL,
    PRIMARY KEY (slot_id, occupant_generation)
);

CREATE FUNCTION moleculeflow.published_result_json(
    p_result moleculeflow.results, p_attempt moleculeflow.attempts
)
RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object(
        'result_id', p_result.id, 'job_id', p_result.job_id,
        'attempt_id', p_result.attempt_id,
        'manifest_sha256', p_result.manifest_sha256,
        'manifest', convert_from(p_result.manifest_bytes, 'UTF8')::jsonb,
        'execution_manifest', convert_from(p_attempt.manifest_bytes, 'UTF8')::jsonb,
        'committed_at', moleculeflow.worker_time(p_result.committed_at))
$$;

CREATE FUNCTION moleculeflow.commit_result(
    p_credential bytea, p_attempt uuid, p_session uuid, p_epoch bigint,
    p_fence bigint, p_manifest_bytes bytea, p_manifest_sha256 text
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    slot moleculeflow.worker_slots%ROWTYPE;
    identity moleculeflow.worker_sessions%ROWTYPE;
    tenant moleculeflow.tenants%ROWTYPE;
    job moleculeflow.jobs%ROWTYPE;
    attempt moleculeflow.attempts%ROWTYPE;
    result moleculeflow.results%ROWTYPE;
    manifest jsonb;
    execution jsonb;
    output_ids uuid[];
    locked_outputs integer;
    instant timestamptz;
BEGIN
    PERFORM moleculeflow.worker_guard();
    IF p_attempt IS NULL OR p_session IS NULL OR p_epoch IS NULL OR p_epoch < 0
        OR p_fence IS NULL OR p_fence < 0 OR p_manifest_bytes IS NULL
        OR octet_length(p_manifest_bytes) NOT BETWEEN 2 AND 262144
        OR p_manifest_sha256 IS DISTINCT FROM encode(sha256(p_manifest_bytes), 'hex') THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;
    BEGIN
        manifest := convert_from(p_manifest_bytes, 'UTF8')::jsonb;
    EXCEPTION WHEN OTHERS THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END;
    IF jsonb_typeof(manifest) <> 'object'
        OR manifest - ARRAY['job_id', 'attempt_id', 'execution_manifest_sha256',
                            'outputs', 'validation', 'provenance'] <> '{}'::jsonb
        OR jsonb_typeof(manifest->'outputs') IS DISTINCT FROM 'array'
        OR jsonb_array_length(manifest->'outputs') NOT BETWEEN 1 AND 32
        OR manifest->'validation'->'passed' IS DISTINCT FROM 'true'::jsonb
        OR manifest->>'attempt_id' IS DISTINCT FROM p_attempt::text THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;
    SELECT array_agg((item->>'artifact_id')::uuid ORDER BY (item->>'artifact_id')::uuid)
        INTO output_ids
        FROM jsonb_array_elements(manifest->'outputs') AS item;
    IF output_ids IS NULL
        OR (SELECT count(DISTINCT value) FROM unnest(output_ids) AS value)
            <> cardinality(output_ids)
        OR (SELECT count(DISTINCT item->>'name')
            FROM jsonb_array_elements(manifest->'outputs') AS item)
            <> cardinality(output_ids) THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;

    SELECT s.* INTO slot FROM moleculeflow.worker_slots s
        WHERE s.credential_sha256 = p_credential AND s.active;
    IF NOT FOUND THEN
        RETURN '"UNAUTHENTICATED"'::jsonb;
    END IF;
    SELECT a.* INTO attempt FROM moleculeflow.attempts a WHERE a.id = p_attempt;
    IF NOT FOUND OR attempt.worker_id <> slot.worker_id THEN
        RETURN '"NOT_FOUND"'::jsonb;
    END IF;

    -- Canonical lock order: tenant, slot/session, authorization, job,
    -- attempt, artifacts sorted by id. DB time is sampled after all locks.
    SELECT * INTO tenant FROM moleculeflow.tenants
        WHERE id = attempt.tenant_id AND active FOR NO KEY UPDATE;
    IF NOT FOUND THEN RETURN '"STALE_LEASE"'::jsonb; END IF;
    SELECT s.* INTO slot FROM moleculeflow.worker_slots s
        WHERE s.credential_sha256 = p_credential AND s.active FOR UPDATE;
    IF NOT FOUND THEN RETURN '"UNAUTHENTICATED"'::jsonb; END IF;
    SELECT * INTO identity FROM moleculeflow.worker_sessions
        WHERE worker_id = slot.worker_id AND session_id = p_session
          AND worker_epoch = p_epoch
        FOR SHARE;
    IF NOT FOUND THEN RETURN '"STALE_LEASE"'::jsonb; END IF;
    SELECT * INTO job FROM moleculeflow.jobs WHERE id = attempt.job_id;
    PERFORM FROM moleculeflow.worker_pool_tenants
        WHERE tenant_id = attempt.tenant_id AND pool = slot.pool FOR SHARE;
    IF NOT FOUND THEN RETURN '"STALE_LEASE"'::jsonb; END IF;
    PERFORM FROM moleculeflow.worker_models
        WHERE worker_id = slot.worker_id AND model_version_id = job.model_version_id
        FOR SHARE;
    IF NOT FOUND THEN RETURN '"STALE_LEASE"'::jsonb; END IF;
    SELECT * INTO job FROM moleculeflow.jobs WHERE id = attempt.job_id
        AND model_version_id = job.model_version_id FOR UPDATE;
    IF NOT FOUND THEN RETURN '"STALE_LEASE"'::jsonb; END IF;
    SELECT a.* INTO attempt FROM moleculeflow.attempts a
        WHERE a.id = p_attempt FOR UPDATE;
    SELECT count(*) INTO locked_outputs FROM (
        SELECT a.id FROM moleculeflow.artifacts a
        WHERE a.id = ANY(output_ids) ORDER BY a.id FOR UPDATE
    ) AS locked;
    instant := clock_timestamp();

    IF attempt.worker_id <> slot.worker_id OR attempt.session_id <> p_session
        OR attempt.slot_id <> slot.slot_id OR attempt.fence <> p_fence
        OR manifest->>'job_id' IS DISTINCT FROM job.id::text THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;

    SELECT * INTO result FROM moleculeflow.results WHERE job_id = job.id;
    IF FOUND THEN
        -- Exact attempt + canonical digest replay returns the original
        -- result even after lease expiry; a changed manifest conflicts.
        IF result.attempt_id = attempt.id
            AND result.manifest_sha256 = p_manifest_sha256 THEN
            RETURN moleculeflow.published_result_json(result, attempt);
        END IF;
        RETURN '"IDEMPOTENCY_CONFLICT"'::jsonb;
    END IF;

    IF slot.current_session_id IS DISTINCT FROM p_session
        OR slot.worker_epoch <> p_epoch
        OR slot.slot_state <> 'BUSY'
        OR slot.occupant_attempt_id IS DISTINCT FROM attempt.id
        OR slot.occupant_generation <> attempt.occupant_generation
        OR attempt.ended_at IS NOT NULL
        OR job.state <> 'RUNNING'
        OR job.current_attempt_id IS DISTINCT FROM attempt.id
        OR job.fence <> attempt.fence
        OR instant >= attempt.lease_expires_at
        OR instant >= attempt.attempt_deadline_at THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;

    execution := convert_from(attempt.manifest_bytes, 'UTF8')::jsonb;
    IF manifest->>'execution_manifest_sha256' IS DISTINCT FROM attempt.manifest_sha256
        OR manifest->'provenance'->>'runtime_sha256'
            IS DISTINCT FROM execution->>'runtime_sha256'
        OR manifest->'provenance'->>'model_sha256'
            IS DISTINCT FROM execution->>'model_sha256'
        OR locked_outputs <> cardinality(output_ids)
        OR EXISTS (
            SELECT FROM jsonb_array_elements(manifest->'outputs') AS item
            LEFT JOIN moleculeflow.artifacts a
              ON a.id = (item->>'artifact_id')::uuid
            WHERE a.id IS NULL OR a.tenant_id <> job.tenant_id
               OR a.purpose <> 'CANDIDATE' OR a.attempt_id IS DISTINCT FROM attempt.id
               OR a.state <> 'VERIFIED'
               OR a.sha256 IS DISTINCT FROM item->>'sha256'
               OR a.media_type IS DISTINCT FROM item->>'media_type'
               OR item->>'name' !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$'
        ) THEN
        RETURN '"INTEGRITY_FAILURE"'::jsonb;
    END IF;

    INSERT INTO moleculeflow.results
        (id, tenant_id, job_id, attempt_id, manifest_bytes, manifest_sha256, committed_at)
        VALUES (gen_random_uuid(), job.tenant_id, job.id, attempt.id,
                p_manifest_bytes, p_manifest_sha256, instant)
        RETURNING * INTO result;
    INSERT INTO moleculeflow.result_outputs
        (result_id, tenant_id, name, artifact_id, sha256, media_type)
        SELECT result.id, job.tenant_id, item->>'name',
               (item->>'artifact_id')::uuid, item->>'sha256', item->>'media_type'
        FROM jsonb_array_elements(manifest->'outputs') AS item;
    UPDATE moleculeflow.artifacts SET purpose = 'PUBLISHED'
        WHERE id = ANY(output_ids);
    UPDATE moleculeflow.attempts SET ended_at = instant WHERE id = attempt.id;
    UPDATE moleculeflow.jobs
        SET state = 'SUCCEEDED', terminal_at = instant, updated_at = instant,
            cleanup_pending = true
        WHERE id = job.id;
    UPDATE moleculeflow.submission_keys
        SET expires_at = greatest(expires_at, instant + interval '24 hours')
        WHERE tenant_id = job.tenant_id AND job_id = job.id AND endpoint_major = 1;
    INSERT INTO moleculeflow.events (id, job_id, event_seq, type, occurred_at, attempt_id, metadata)
        SELECT gen_random_uuid(), job.id, coalesce(max(event_seq), 0) + 1,
            'RESULT_COMMITTED', instant, attempt.id, jsonb_build_object(
                'fence', attempt.fence::text, 'result_id', result.id,
                'manifest_sha256', result.manifest_sha256,
                'cleanup_attestation_scope', 'process_group')
        FROM moleculeflow.events WHERE job_id = job.id;
    RETURN moleculeflow.published_result_json(result, attempt);
END;
$$;

CREATE FUNCTION moleculeflow.confirm_cleanup(
    p_credential bytea, p_session uuid, p_epoch bigint, p_slot uuid,
    p_generation bigint, p_attempt_ids uuid[]
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    slot moleculeflow.worker_slots%ROWTYPE;
    cohort uuid[];
    instant timestamptz;
BEGIN
    PERFORM moleculeflow.worker_guard();
    IF p_session IS NULL OR p_epoch IS NULL OR p_epoch < 0 OR p_slot IS NULL
        OR p_generation IS NULL OR p_generation <= 0
        OR p_attempt_ids IS NULL OR cardinality(p_attempt_ids) NOT BETWEEN 1 AND 8
        OR (SELECT count(DISTINCT value) FROM unnest(p_attempt_ids) AS value)
            <> cardinality(p_attempt_ids) THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;
    SELECT s.* INTO slot FROM moleculeflow.worker_slots s
        WHERE s.credential_sha256 = p_credential AND s.active FOR UPDATE;
    IF NOT FOUND THEN
        RETURN '"UNAUTHENTICATED"'::jsonb;
    END IF;
    IF slot.slot_id <> p_slot THEN
        RETURN '"FORBIDDEN"'::jsonb;
    END IF;
    PERFORM FROM moleculeflow.worker_sessions
        WHERE worker_id = slot.worker_id AND session_id = p_session
          AND worker_epoch = p_epoch
        FOR SHARE;
    IF NOT FOUND OR slot.current_session_id IS DISTINCT FROM p_session
        OR slot.worker_epoch <> p_epoch THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;
    SELECT array_agg(id ORDER BY id) INTO cohort FROM moleculeflow.attempts
        WHERE slot_id = p_slot AND occupant_generation = p_generation;
    IF cohort IS NULL
        OR cohort <> (SELECT array_agg(value ORDER BY value)
                      FROM unnest(p_attempt_ids) AS value) THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;
    IF slot.slot_state = 'IDLE' AND slot.occupant_attempt_id IS NULL
        AND slot.occupant_generation = p_generation THEN
        RETURN jsonb_build_object('slot_id', slot.slot_id, 'slot_state', 'IDLE');
    END IF;
    IF slot.occupant_generation <> p_generation
        OR slot.occupant_attempt_id IS NULL
        OR NOT (slot.occupant_attempt_id = ANY(p_attempt_ids)) THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;
    -- Lock cohort jobs/attempts in sorted order before freeing the slot.
    PERFORM FROM moleculeflow.jobs
        WHERE id IN (SELECT job_id FROM moleculeflow.attempts
                     WHERE id = ANY(p_attempt_ids))
        ORDER BY id FOR UPDATE;
    PERFORM FROM moleculeflow.attempts
        WHERE id = ANY(p_attempt_ids) ORDER BY id FOR UPDATE;
    IF EXISTS (
        SELECT FROM moleculeflow.attempts a JOIN moleculeflow.jobs j ON j.id = a.job_id
        WHERE a.id = ANY(p_attempt_ids)
          AND a.ended_at IS NULL AND j.state NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED')
    ) THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;
    instant := clock_timestamp();
    INSERT INTO moleculeflow.cleanup_attestations
        (slot_id, occupant_generation, session_id, attempt_ids,
         attestation_scope, attested_at)
        VALUES (p_slot, p_generation, p_session, cohort, 'process_group', instant)
        ON CONFLICT (slot_id, occupant_generation) DO NOTHING;
    UPDATE moleculeflow.attempts SET ended_at = coalesce(ended_at, instant)
        WHERE id = ANY(p_attempt_ids);
    UPDATE moleculeflow.jobs SET cleanup_pending = false, updated_at = instant
        WHERE id IN (SELECT job_id FROM moleculeflow.attempts
                     WHERE id = ANY(p_attempt_ids));
    UPDATE moleculeflow.worker_slots
        SET slot_state = 'IDLE', occupant_attempt_id = NULL
        WHERE slot_id = p_slot;
    RETURN jsonb_build_object('slot_id', p_slot, 'slot_state', 'IDLE');
END;
$$;

CREATE FUNCTION moleculeflow.get_published_result(p_tenant uuid, p_job uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    result moleculeflow.results%ROWTYPE;
    attempt moleculeflow.attempts%ROWTYPE;
BEGIN
    IF NOT pg_try_advisory_xact_lock_shared(5579797646051470437) THEN
        RAISE EXCEPTION 'migration in progress' USING ERRCODE = 'lock_not_available';
    END IF;
    IF NOT EXISTS (
        SELECT FROM moleculeflow.tenants WHERE id = p_tenant AND active
    ) THEN
        RETURN '"FORBIDDEN"'::jsonb;
    END IF;
    SELECT * INTO result FROM moleculeflow.results
        WHERE tenant_id = p_tenant AND job_id = p_job;
    IF NOT FOUND THEN
        RETURN '"NOT_FOUND"'::jsonb;
    END IF;
    SELECT * INTO STRICT attempt FROM moleculeflow.attempts WHERE id = result.attempt_id;
    RETURN moleculeflow.published_result_json(result, attempt);
END;
$$;

-- Tenant download authorization (OpenAPI downloadArtifact): owned verified
-- inputs and published outputs referenced by the tenant's own results.
-- Unpublished candidates and cross-tenant outputs are never visible.
CREATE FUNCTION moleculeflow.tenant_downloadable_artifact(
    p_tenant uuid, p_artifact uuid
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    artifact moleculeflow.artifacts%ROWTYPE;
BEGIN
    IF NOT pg_try_advisory_xact_lock_shared(5579797646051470437) THEN
        RAISE EXCEPTION 'migration in progress' USING ERRCODE = 'lock_not_available';
    END IF;
    SELECT a.* INTO artifact
        FROM moleculeflow.artifacts a
        JOIN moleculeflow.tenants t ON t.id = a.tenant_id AND t.active
        WHERE a.tenant_id = p_tenant AND a.id = p_artifact
          AND a.state = 'VERIFIED'
          AND (a.purpose = 'INPUT'
               OR (a.purpose = 'PUBLISHED' AND EXISTS (
                   SELECT FROM moleculeflow.result_outputs o
                   JOIN moleculeflow.results r ON r.id = o.result_id
                   WHERE o.tenant_id = p_tenant AND o.artifact_id = a.id
                     AND o.sha256 = a.sha256 AND r.tenant_id = p_tenant)));
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    RETURN jsonb_build_object(
        'id', artifact.id, 'tenant_id', artifact.tenant_id,
        'purpose', artifact.purpose, 'state', artifact.state,
        'sha256', artifact.sha256, 'size_bytes', artifact.size_bytes,
        'media_type', artifact.media_type, 'storage_key', artifact.storage_key,
        'object_version', artifact.object_version);
END;
$$;

REVOKE ALL ON FUNCTION
    moleculeflow.published_result_json(moleculeflow.results, moleculeflow.attempts),
    moleculeflow.commit_result(bytea, uuid, uuid, bigint, bigint, bytea, text),
    moleculeflow.confirm_cleanup(bytea, uuid, bigint, uuid, bigint, uuid[]),
    moleculeflow.get_published_result(uuid, uuid),
    moleculeflow.tenant_downloadable_artifact(uuid, uuid)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    moleculeflow.commit_result(bytea, uuid, uuid, bigint, bigint, bytea, text),
    moleculeflow.confirm_cleanup(bytea, uuid, bigint, uuid, bigint, uuid[])
    TO moleculeflow_worker_api;
GRANT EXECUTE ON FUNCTION moleculeflow.get_published_result(uuid, uuid)
    TO moleculeflow_submission;
GRANT EXECUTE ON FUNCTION
    moleculeflow.tenant_downloadable_artifact(uuid, uuid)
    TO moleculeflow_artifact;
