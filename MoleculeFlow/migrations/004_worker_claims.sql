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

CREATE TABLE moleculeflow.claim_receipt_budget (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    max_receipts integer NOT NULL DEFAULT 100000 CHECK (max_receipts BETWEEN 1 AND 1000000),
    used integer NOT NULL DEFAULT 0 CHECK (used BETWEEN 0 AND max_receipts)
);

INSERT INTO moleculeflow.claim_receipt_budget DEFAULT VALUES;

CREATE FUNCTION moleculeflow.worker_guard()
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF session_user <> 'moleculeflow_worker_api' THEN
        RAISE EXCEPTION 'worker service login required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NOT pg_try_advisory_xact_lock_shared(5579797646051470437) THEN
        RAISE EXCEPTION 'migration in progress' USING ERRCODE = 'lock_not_available';
    END IF;
    IF current_setting('fsync') <> 'on' OR current_setting('synchronous_commit') <> 'on'
        OR current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'worker operations require durable read committed transactions';
    END IF;
END;
$$;

CREATE FUNCTION moleculeflow.worker_time(p_time timestamptz)
RETURNS text LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
    SELECT regexp_replace(to_char(p_time AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'),
                          '\.000000$', '') || 'Z'
$$;

CREATE FUNCTION moleculeflow.worker_resources_fit(p_need jsonb, p_cpu bigint, p_memory bigint)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(
        jsonb_typeof(p_need) = 'object'
        AND p_need - ARRAY['cpu_millicores', 'memory_bytes', 'gpu_count', 'gpu_memory_bytes']
            = '{}'::jsonb
        AND jsonb_typeof(p_need->'cpu_millicores') = 'number'
        AND jsonb_typeof(p_need->'memory_bytes') = 'number'
        AND p_need->>'cpu_millicores' ~ '^[1-9][0-9]*$'
        AND p_need->>'memory_bytes' ~ '^[1-9][0-9]*$'
        AND p_need->'cpu_millicores' <= to_jsonb(p_cpu)
        AND p_need->'memory_bytes' <= to_jsonb(p_memory)
        AND p_need->'gpu_count' = '0'::jsonb
        AND p_need->'gpu_memory_bytes' = '0'::jsonb, false)
$$;

-- T201 manifests use fixed ASCII keys and safe integers, including mock config.
-- Refuse values outside that profile before constructing the RFC 8785 bytes.
CREATE FUNCTION moleculeflow.worker_manifest_json(p_value jsonb)
RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
BEGIN
    CASE jsonb_typeof(p_value)
        WHEN 'object' THEN
            IF EXISTS (SELECT FROM jsonb_object_keys(p_value) k WHERE k !~ '^[a-z0-9_]+$') THEN
                RAISE EXCEPTION 'unsupported execution manifest key';
            END IF;
            RETURN (SELECT '{' || coalesce(string_agg(to_jsonb(k)::text || ':' ||
                moleculeflow.worker_manifest_json(v), ',' ORDER BY k COLLATE "C"), '') || '}'
                FROM jsonb_each(p_value) AS item(k, v));
        WHEN 'array' THEN
            RETURN (SELECT '[' || coalesce(string_agg(moleculeflow.worker_manifest_json(v),
                ',' ORDER BY n), '') || ']'
                FROM jsonb_array_elements(p_value) WITH ORDINALITY AS item(v, n));
        WHEN 'number' THEN
            IF p_value::text !~ '^-?(0|[1-9][0-9]*)$'
                OR abs(p_value::numeric) > 9007199254740991 THEN
                RAISE EXCEPTION 'unsupported execution manifest number';
            END IF;
            RETURN p_value::text;
        ELSE RETURN p_value::text;
    END CASE;
END;
$$;

CREATE FUNCTION moleculeflow.register_worker(p_credential bytea, p_profile jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    slot moleculeflow.worker_slots%ROWTYPE;
    identity moleculeflow.worker_sessions%ROWTYPE;
    boot uuid;
    approved bigint;
BEGIN
    PERFORM moleculeflow.worker_guard();
    SELECT s.* INTO slot FROM moleculeflow.worker_slots s
        WHERE s.credential_sha256 = p_credential AND s.active FOR UPDATE;
    IF NOT FOUND THEN
        RETURN '"UNAUTHENTICATED"'::jsonb;
    END IF;
    IF jsonb_typeof(p_profile) IS DISTINCT FROM 'object'
        OR p_profile - ARRAY['worker_id', 'boot_id', 'slot_id', 'pool', 'model_version_ids',
                             'runtime_sha256', 'reported_resources'] <> '{}'::jsonb
        OR jsonb_typeof(p_profile->'model_version_ids') IS DISTINCT FROM 'array'
        OR NOT coalesce(p_profile->>'boot_id' ~
            '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', false) THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;
    IF jsonb_array_length(p_profile->'model_version_ids') NOT BETWEEN 1 AND 32 THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;
    IF p_profile->'worker_id' IS DISTINCT FROM to_jsonb(slot.worker_id)
        OR p_profile->'slot_id' IS DISTINCT FROM to_jsonb(slot.slot_id)
        OR p_profile->'pool' IS DISTINCT FROM to_jsonb(slot.pool)
        OR p_profile->'runtime_sha256' IS DISTINCT FROM to_jsonb(slot.runtime_sha256)
        OR NOT moleculeflow.worker_resources_fit(
            p_profile->'reported_resources', slot.cpu_millicores, slot.memory_bytes) THEN
        RETURN '"FORBIDDEN"'::jsonb;
    END IF;
    SELECT count(*) INTO approved FROM (
        SELECT m.model_version_id FROM moleculeflow.worker_models m
        WHERE m.worker_id = slot.worker_id
          AND p_profile->'model_version_ids' @> jsonb_build_array(m.model_version_id)
        ORDER BY m.model_version_id FOR SHARE
    ) AS allowed;
    IF approved <> jsonb_array_length(p_profile->'model_version_ids') THEN
        RETURN '"FORBIDDEN"'::jsonb;
    END IF;
    boot := (p_profile->>'boot_id')::uuid;
    SELECT * INTO identity FROM moleculeflow.worker_sessions
        WHERE worker_id = slot.worker_id AND boot_id = boot;
    IF FOUND THEN
        IF identity.profile <> p_profile THEN
            RETURN '"IDEMPOTENCY_CONFLICT"'::jsonb;
        END IF;
    ELSE
        IF slot.worker_epoch = 9223372036854775807 THEN
            RETURN '"IDENTITY_EXHAUSTED"'::jsonb;
        END IF;
        INSERT INTO moleculeflow.worker_sessions (session_id, worker_id, worker_epoch, boot_id, profile)
            VALUES (gen_random_uuid(), slot.worker_id, slot.worker_epoch + 1, boot, p_profile)
            RETURNING * INTO identity;
        UPDATE moleculeflow.worker_slots
            SET current_session_id = identity.session_id, worker_epoch = identity.worker_epoch,
                slot_state = CASE WHEN occupant_attempt_id IS NULL THEN slot_state ELSE 'QUARANTINED' END
            WHERE slot_id = slot.slot_id RETURNING * INTO slot;
    END IF;
    RETURN jsonb_build_object('worker_id', slot.worker_id, 'slot_id', slot.slot_id,
        'worker_session_id', identity.session_id, 'worker_epoch', identity.worker_epoch::text,
        'slot_state', slot.slot_state, 'heartbeat_interval_seconds', 15,
        'approved_resources', jsonb_build_object('cpu_millicores', slot.cpu_millicores,
            'memory_bytes', slot.memory_bytes, 'gpu_count', 0, 'gpu_memory_bytes', 0),
        'server_time', moleculeflow.worker_time(clock_timestamp()));
END;
$$;

CREATE FUNCTION moleculeflow.worker_claim_response(
    p_request uuid, p_time timestamptz, p_attempt moleculeflow.attempts,
    p_epoch bigint, p_disposition text
)
RETURNS jsonb LANGUAGE sql SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('request_id', p_request,
        'server_time', moleculeflow.worker_time(p_time),
        'retry_after_ms', CASE WHEN p_attempt.id IS NULL THEN 1000 ELSE 0 END,
        'grants', CASE WHEN p_attempt.id IS NULL THEN '[]'::jsonb ELSE
            jsonb_build_array(jsonb_build_object(
                'attempt_id', p_attempt.id, 'job_id', p_attempt.job_id,
                'worker_session_id', p_attempt.session_id, 'worker_epoch', p_epoch::text,
                'slot_id', p_attempt.slot_id, 'occupant_generation', p_attempt.occupant_generation::text,
                'fence', p_attempt.fence::text, 'disposition', p_disposition,
                'lease_expires_at', moleculeflow.worker_time(p_attempt.lease_expires_at),
                'attempt_deadline_at', moleculeflow.worker_time(p_attempt.attempt_deadline_at),
                'manifest_sha256', p_attempt.manifest_sha256,
                'manifest', convert_from(p_attempt.manifest_bytes, 'UTF8')::jsonb))
            END)
$$;

CREATE FUNCTION moleculeflow.claim_worker(
    p_credential bytea, p_session uuid, p_epoch bigint, p_slot uuid, p_request uuid, p_max integer
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    slot moleculeflow.worker_slots%ROWTYPE;
    identity moleculeflow.worker_sessions%ROWTYPE;
    receipt moleculeflow.claim_receipts%ROWTYPE;
    tenant moleculeflow.tenants%ROWTYPE;
    job moleculeflow.jobs%ROWTYPE;
    attempt moleculeflow.attempts%ROWTYPE;
    budget moleculeflow.claim_receipt_budget%ROWTYPE;
    candidate record;
    submission jsonb;
    inputs jsonb;
    refs jsonb;
    manifest jsonb;
    contents bytea;
    instant timestamptz;
    deadline timestamptz;
    disposition text;
    lock_skipped boolean := false;
BEGIN
    PERFORM moleculeflow.worker_guard();
    IF p_session IS NULL OR p_epoch IS NULL OR p_epoch < 0 OR p_slot IS NULL
        OR p_request IS NULL OR p_max IS NULL OR p_max NOT BETWEEN 1 AND 8 THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;
    SELECT s.* INTO slot FROM moleculeflow.worker_slots s
        WHERE s.credential_sha256 = p_credential AND s.active;
    IF NOT FOUND THEN
        RETURN '"UNAUTHENTICATED"'::jsonb;
    END IF;
    IF slot.slot_id <> p_slot THEN
        RETURN '"FORBIDDEN"'::jsonb;
    END IF;
    SELECT * INTO identity FROM moleculeflow.worker_sessions
        WHERE worker_id = slot.worker_id AND session_id = p_session AND worker_epoch = p_epoch;
    IF NOT FOUND THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;

    FOR candidate IN
        WITH candidates AS MATERIALIZED (
            SELECT j.id, j.tenant_id, j.available_at FROM moleculeflow.jobs j
            JOIN moleculeflow.tenants t ON t.id = j.tenant_id AND t.active
            JOIN moleculeflow.worker_pool_tenants p ON p.tenant_id = j.tenant_id AND p.pool = slot.pool
            JOIN moleculeflow.worker_models m ON m.worker_id = slot.worker_id
                AND m.model_version_id = j.model_version_id
            WHERE slot.current_session_id = p_session AND slot.slot_state = 'IDLE'
              AND NOT EXISTS (SELECT FROM moleculeflow.claim_receipts r
                              WHERE r.worker_id = slot.worker_id AND r.request_id = p_request)
              AND NOT EXISTS (SELECT FROM moleculeflow.claim_receipt_budget b WHERE b.used = b.max_receipts)
              AND j.state = 'QUEUED' AND j.current_attempt_id IS NULL AND j.attempt_count < 3
              AND j.available_at <= clock_timestamp()
              AND j.created_at > clock_timestamp() - interval '24 hours'
              AND identity.profile->'model_version_ids' @> jsonb_build_array(j.model_version_id)
              AND moleculeflow.worker_resources_fit(
                  convert_from(j.manifest_bytes, 'UTF8')::jsonb->'resources',
                  least(slot.cpu_millicores, (identity.profile->'reported_resources'->>'cpu_millicores')::bigint),
                  least(slot.memory_bytes, (identity.profile->'reported_resources'->>'memory_bytes')::bigint))
              AND (SELECT count(*) FROM moleculeflow.attempts a
                   WHERE a.tenant_id = j.tenant_id AND a.ended_at IS NULL) < t.max_active_slots
            ORDER BY j.available_at, j.id LIMIT 64
        )
        SELECT * FROM (SELECT * FROM candidates
            UNION ALL SELECT NULL::uuid, NULL::uuid, 'infinity'::timestamptz) AS choices
        ORDER BY available_at, id
    LOOP
        BEGIN
            IF candidate.id IS NOT NULL THEN
                SELECT * INTO tenant FROM moleculeflow.tenants
                    WHERE id = candidate.tenant_id AND active
                    FOR NO KEY UPDATE SKIP LOCKED;
                IF NOT FOUND THEN
                    lock_skipped := true;
                    RAISE SQLSTATE 'MF001';
                END IF;
            END IF;

            SELECT s.* INTO slot FROM moleculeflow.worker_slots s
                WHERE s.credential_sha256 = p_credential AND s.active FOR UPDATE;
            IF NOT FOUND THEN RETURN '"UNAUTHENTICATED"'::jsonb; END IF;
            IF slot.slot_id <> p_slot OR slot.worker_id <> identity.worker_id THEN
                RETURN '"FORBIDDEN"'::jsonb;
            END IF;
            SELECT * INTO identity FROM moleculeflow.worker_sessions
                WHERE worker_id = slot.worker_id AND session_id = p_session AND worker_epoch = p_epoch
                FOR SHARE;
            IF NOT FOUND THEN RETURN '"STALE_LEASE"'::jsonb; END IF;

            SELECT r.* INTO receipt FROM moleculeflow.claim_receipts r
                WHERE r.worker_id = slot.worker_id AND r.request_id = p_request;
            IF FOUND THEN
                IF receipt.session_id <> p_session THEN RETURN '"STALE_LEASE"'::jsonb; END IF;
                IF receipt.max_jobs <> p_max THEN RETURN '"IDEMPOTENCY_CONFLICT"'::jsonb; END IF;
                IF receipt.attempt_id IS NULL THEN
                    RETURN moleculeflow.worker_claim_response(p_request, clock_timestamp(),
                                                              NULL, p_epoch, NULL);
                END IF;

                SELECT a.* INTO attempt FROM moleculeflow.attempts a
                WHERE a.id = receipt.attempt_id AND a.worker_id = slot.worker_id
                  AND a.session_id = p_session AND a.slot_id = p_slot
                FOR SHARE;
                IF NOT FOUND THEN RETURN '"FORBIDDEN"'::jsonb; END IF;
                -- Lock every mutable authorization row before evaluating
                -- disposition, so READ COMMITTED cannot assemble ACTIVE
                -- from states that never coexisted.
                SELECT * INTO tenant FROM moleculeflow.tenants
                    WHERE id = attempt.tenant_id AND active FOR NO KEY UPDATE;
                IF NOT FOUND THEN RETURN '"FORBIDDEN"'::jsonb; END IF;
                PERFORM FROM moleculeflow.worker_pool_tenants
                    WHERE tenant_id = attempt.tenant_id AND pool = slot.pool
                    FOR SHARE;
                IF NOT FOUND THEN RETURN '"FORBIDDEN"'::jsonb; END IF;
                SELECT * INTO STRICT job FROM moleculeflow.jobs
                    WHERE id = attempt.job_id FOR SHARE;
                PERFORM FROM moleculeflow.worker_models
                    WHERE worker_id = slot.worker_id
                      AND model_version_id = job.model_version_id
                    FOR SHARE;
                IF NOT FOUND THEN
                    RETURN moleculeflow.worker_claim_response(
                        p_request, clock_timestamp(), attempt, p_epoch, 'REVOKED');
                END IF;
                instant := clock_timestamp();
                manifest := convert_from(attempt.manifest_bytes, 'UTF8')::jsonb;
                disposition := CASE
                    WHEN job.state IN ('SUCCEEDED', 'FAILED', 'CANCELLED') THEN 'TERMINAL'
                    WHEN slot.current_session_id = p_session AND slot.worker_epoch = p_epoch
                        AND slot.slot_state = 'BUSY' AND slot.occupant_attempt_id = attempt.id
                        AND slot.occupant_generation = attempt.occupant_generation
                        AND job.state = 'RUNNING' AND job.current_attempt_id = attempt.id
                        AND job.fence = attempt.fence AND attempt.ended_at IS NULL
                        AND instant < least(attempt.lease_expires_at, attempt.attempt_deadline_at)
                        AND identity.profile->>'pool' = slot.pool
                        AND manifest->>'runtime_sha256' = slot.runtime_sha256
                        AND moleculeflow.worker_resources_fit(manifest->'resources',
                                                            slot.cpu_millicores, slot.memory_bytes)
                    THEN 'ACTIVE' ELSE 'REVOKED' END;
                RETURN moleculeflow.worker_claim_response(p_request, instant, attempt, p_epoch, disposition);
            END IF;

            IF slot.current_session_id IS DISTINCT FROM p_session OR slot.worker_epoch <> p_epoch THEN
                RETURN '"STALE_LEASE"'::jsonb;
            END IF;
            IF slot.slot_state <> 'IDLE' OR slot.occupant_attempt_id IS NOT NULL THEN
                RETURN '"SLOT_UNAVAILABLE"'::jsonb;
            END IF;
            IF identity.profile->>'runtime_sha256' <> slot.runtime_sha256
                OR identity.profile->>'pool' <> slot.pool THEN
                RETURN '"FORBIDDEN"'::jsonb;
            END IF;
            IF slot.occupant_generation = 9223372036854775807 THEN
                RETURN '"IDENTITY_EXHAUSTED"'::jsonb;
            END IF;

            IF candidate.id IS NOT NULL THEN
                SELECT j.* INTO job FROM moleculeflow.jobs j
                JOIN moleculeflow.worker_pool_tenants p ON p.tenant_id = j.tenant_id AND p.pool = slot.pool
                JOIN moleculeflow.worker_models m ON m.worker_id = slot.worker_id
                    AND m.model_version_id = j.model_version_id
                WHERE j.id = candidate.id AND j.tenant_id = tenant.id
                FOR UPDATE OF j SKIP LOCKED FOR SHARE OF p, m SKIP LOCKED;
                IF NOT FOUND THEN
                    lock_skipped := true;
                    RAISE SQLSTATE 'MF001';
                END IF;
                submission := convert_from(job.manifest_bytes, 'UTF8')::jsonb;
                WITH locked AS MATERIALIZED (
                    SELECT a.* FROM moleculeflow.artifacts a
                    WHERE a.tenant_id = job.tenant_id AND a.purpose = 'INPUT' AND a.state = 'VERIFIED'
                      AND EXISTS (SELECT FROM moleculeflow.job_inputs i WHERE
                        i.tenant_id = a.tenant_id AND i.artifact_id = a.id AND i.job_id = job.id)
                    ORDER BY a.id FOR SHARE OF a
                )
                SELECT jsonb_agg(jsonb_build_object('artifact_id', a.id, 'sha256', i.sha256,
                    'size_bytes', a.size_bytes, 'media_type', a.media_type, 'kind', 'INPUT',
                    'status', 'VERIFIED', 'created_at', moleculeflow.worker_time(a.created_at)) ORDER BY i.ordinal),
                    jsonb_agg(jsonb_build_object('artifact_id', a.id, 'sha256', i.sha256) ORDER BY i.ordinal)
                INTO inputs, refs
                FROM moleculeflow.job_inputs i JOIN locked a ON a.id = i.artifact_id AND a.sha256 = i.sha256
                WHERE i.tenant_id = job.tenant_id AND i.job_id = job.id;
            END IF;

            IF candidate.id IS NULL AND lock_skipped THEN
                -- Contention is transient: return empty without burning
                -- the request ID into a durable empty receipt.
                RETURN moleculeflow.worker_claim_response(
                    p_request, clock_timestamp(), NULL, p_epoch, NULL);
            END IF;
            SELECT * INTO STRICT budget FROM moleculeflow.claim_receipt_budget FOR UPDATE;
            IF budget.used = budget.max_receipts THEN RETURN '"CAPACITY_UNAVAILABLE"'::jsonb; END IF;
            instant := clock_timestamp();
            IF candidate.id IS NOT NULL THEN
                IF job.state <> 'QUEUED' OR job.current_attempt_id IS NOT NULL OR job.attempt_count >= 3
                    OR job.available_at > instant OR job.created_at <= instant - interval '24 hours'
                    OR NOT (identity.profile->'model_version_ids' @> jsonb_build_array(job.model_version_id))
                    OR NOT moleculeflow.worker_resources_fit(submission->'resources',
                        least(slot.cpu_millicores, (identity.profile->'reported_resources'->>'cpu_millicores')::bigint),
                        least(slot.memory_bytes, (identity.profile->'reported_resources'->>'memory_bytes')::bigint))
                    OR EXISTS (SELECT FROM moleculeflow.attempts a
                               WHERE a.job_id = job.id AND a.ended_at IS NULL)
                    OR (SELECT count(*) FROM moleculeflow.attempts a
                        WHERE a.tenant_id = tenant.id AND a.ended_at IS NULL) >= tenant.max_active_slots THEN
                    RAISE SQLSTATE 'MF001';
                END IF;
                IF refs IS DISTINCT FROM submission->'inputs' OR inputs IS NULL THEN
                    RAISE EXCEPTION 'claim input provenance differs from the submission';
                END IF;
                IF job.fence = 9223372036854775807 THEN RETURN '"IDENTITY_EXHAUSTED"'::jsonb; END IF;

                manifest := jsonb_build_object(
                    'job_id', job.id, 'model_version_id', job.model_version_id,
                    'model_sha256', job.model_sha256, 'adapter_sha256', submission->'adapter_sha256',
                    'runtime_sha256', slot.runtime_sha256, 'input_artifacts', inputs,
                    'config', submission->'config', 'seed', submission->'seed',
                    'resources', submission->'resources', 'max_runtime_seconds', job.max_runtime_seconds,
                    'batch_compatibility_key', encode(sha256(convert_to(
                        '{"job_id":"' || job.id::text || '"}', 'UTF8')), 'hex'));
                contents := convert_to(moleculeflow.worker_manifest_json(manifest), 'UTF8');
                deadline := instant + make_interval(secs => job.max_runtime_seconds);
                INSERT INTO moleculeflow.attempts
                    (id, tenant_id, job_id, attempt_no, fence, worker_id, session_id, slot_id,
                     occupant_generation, started_at, lease_expires_at, attempt_deadline_at,
                     manifest_bytes, manifest_sha256)
                    VALUES (gen_random_uuid(), tenant.id, job.id, job.attempt_count + 1, job.fence + 1,
                        slot.worker_id, p_session, p_slot, slot.occupant_generation + 1, instant,
                        least(instant + interval '60 seconds', deadline), deadline,
                        contents, encode(sha256(contents), 'hex')) RETURNING * INTO attempt;
                UPDATE moleculeflow.worker_slots SET slot_state = 'BUSY',
                    occupant_attempt_id = attempt.id, occupant_generation = attempt.occupant_generation
                    WHERE slot_id = p_slot;
                UPDATE moleculeflow.jobs SET state = 'RUNNING', current_attempt_id = attempt.id,
                    fence = attempt.fence, attempt_count = attempt.attempt_no, updated_at = instant
                    WHERE id = job.id AND tenant_id = tenant.id;
                INSERT INTO moleculeflow.events (id, job_id, event_seq, type, occurred_at, attempt_id, metadata)
                    SELECT gen_random_uuid(), job.id, coalesce(max(event_seq), 0) + 1,
                        'ATTEMPT_CLAIMED', instant, attempt.id, jsonb_build_object(
                            'fence', attempt.fence::text, 'worker_session_id', p_session,
                            'slot_id', p_slot, 'occupant_generation', attempt.occupant_generation::text)
                    FROM moleculeflow.events WHERE job_id = job.id;
            ELSE
                attempt := NULL;
            END IF;
            INSERT INTO moleculeflow.claim_receipts (worker_id, request_id, session_id, max_jobs, attempt_id)
                VALUES (slot.worker_id, p_request, p_session, p_max, attempt.id);
            UPDATE moleculeflow.claim_receipt_budget SET used = used + 1;
            RETURN moleculeflow.worker_claim_response(p_request, instant, attempt, p_epoch, 'ACTIVE');
        EXCEPTION WHEN SQLSTATE 'MF001' THEN
            -- Roll back this candidate's locks before trying another tenant.
            NULL;
        END;
    END LOOP;
    RAISE EXCEPTION 'claim candidate search did not complete';
END;
$$;

REVOKE ALL ON FUNCTION moleculeflow.worker_guard(), moleculeflow.worker_time(timestamptz),
    moleculeflow.worker_resources_fit(jsonb, bigint, bigint), moleculeflow.worker_manifest_json(jsonb),
    moleculeflow.register_worker(bytea, jsonb),
    moleculeflow.worker_claim_response(uuid, timestamptz, moleculeflow.attempts, bigint, text),
    moleculeflow.claim_worker(bytea, uuid, bigint, uuid, uuid, integer) FROM PUBLIC;

GRANT USAGE ON SCHEMA moleculeflow, moleculeflow_meta TO moleculeflow_worker_api;
GRANT SELECT ON moleculeflow_meta.schema_migrations TO moleculeflow_worker_api;
GRANT EXECUTE ON FUNCTION moleculeflow.register_worker(bytea, jsonb),
    moleculeflow.claim_worker(bytea, uuid, bigint, uuid, uuid, integer) TO moleculeflow_worker_api;
