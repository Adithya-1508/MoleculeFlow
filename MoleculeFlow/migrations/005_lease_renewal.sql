ALTER TABLE moleculeflow.attempts
    ADD COLUMN phase text NOT NULL DEFAULT 'LOADING'
        CHECK (phase IN ('LOADING', 'EXECUTING', 'UPLOADING', 'VALIDATING'));

CREATE FUNCTION moleculeflow.renew_attempt(
    p_credential bytea, p_attempt uuid, p_session uuid, p_epoch bigint,
    p_fence bigint, p_phase text
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    slot moleculeflow.worker_slots%ROWTYPE;
    identity moleculeflow.worker_sessions%ROWTYPE;
    tenant moleculeflow.tenants%ROWTYPE;
    job moleculeflow.jobs%ROWTYPE;
    attempt moleculeflow.attempts%ROWTYPE;
    instant timestamptz;
    expiry timestamptz;
BEGIN
    PERFORM moleculeflow.worker_guard();
    IF p_attempt IS NULL OR p_session IS NULL OR p_epoch IS NULL OR p_epoch < 0
        OR p_fence IS NULL OR p_fence < 0
        OR p_phase NOT IN ('LOADING', 'EXECUTING', 'UPLOADING', 'VALIDATING') THEN
        RETURN '"VALIDATION_FAILED"'::jsonb;
    END IF;
    SELECT s.* INTO slot FROM moleculeflow.worker_slots s
        WHERE s.credential_sha256 = p_credential AND s.active;
    IF NOT FOUND THEN
        RETURN '"UNAUTHENTICATED"'::jsonb;
    END IF;
    -- Candidate identifiers may be read unlocked; every predicate is
    -- revalidated after locking in canonical order below.
    SELECT a.* INTO attempt FROM moleculeflow.attempts a WHERE a.id = p_attempt;
    IF NOT FOUND OR attempt.worker_id <> slot.worker_id THEN
        RETURN '"NOT_FOUND"'::jsonb;
    END IF;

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
    -- Authorization SHARE locks precede job/attempt locks, matching the
    -- canonical order (tenant, slot/session, authorization, job, attempt).
    -- model_version_id is read unlocked as a candidate and revalidated
    -- against the locked job row below.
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

    instant := clock_timestamp();
    IF slot.current_session_id IS DISTINCT FROM p_session
        OR slot.worker_epoch <> p_epoch
        OR slot.slot_state <> 'BUSY'
        OR slot.occupant_attempt_id IS DISTINCT FROM attempt.id
        OR slot.occupant_generation <> attempt.occupant_generation
        OR attempt.worker_id <> slot.worker_id
        OR attempt.session_id <> p_session
        OR attempt.slot_id <> slot.slot_id
        OR attempt.fence <> p_fence
        OR attempt.ended_at IS NOT NULL
        OR job.state <> 'RUNNING'
        OR job.current_attempt_id IS DISTINCT FROM attempt.id
        OR job.fence <> attempt.fence
        OR instant >= attempt.lease_expires_at
        OR instant >= attempt.attempt_deadline_at THEN
        RETURN '"STALE_LEASE"'::jsonb;
    END IF;

    expiry := least(greatest(attempt.lease_expires_at, instant + interval '60 seconds'),
                    attempt.attempt_deadline_at);
    UPDATE moleculeflow.attempts
        SET lease_expires_at = expiry, phase = p_phase
        WHERE id = attempt.id;
    UPDATE moleculeflow.jobs SET updated_at = instant WHERE id = job.id;
    INSERT INTO moleculeflow.events (id, job_id, event_seq, type, occurred_at, attempt_id, metadata)
        SELECT gen_random_uuid(), job.id, coalesce(max(event_seq), 0) + 1,
            'LEASE_RENEWED', instant, attempt.id, jsonb_build_object(
                'fence', attempt.fence::text, 'reported_phase', p_phase,
                'lease_expires_at', moleculeflow.worker_time(expiry))
        FROM moleculeflow.events WHERE job_id = job.id;
    RETURN jsonb_build_object('attempt_id', attempt.id, 'fence', attempt.fence::text,
        'lease_expires_at', moleculeflow.worker_time(expiry),
        'server_time', moleculeflow.worker_time(instant));
END;
$$;

REVOKE ALL ON FUNCTION moleculeflow.renew_attempt(bytea, uuid, uuid, bigint, bigint, text)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION moleculeflow.renew_attempt(bytea, uuid, uuid, bigint, bigint, text)
    TO moleculeflow_worker_api;
