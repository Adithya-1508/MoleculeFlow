-- Receipt/session retention (owner decision 2026-12-31, Option A):
-- time-based sweep, default 7 days, database-enforced 24-hour floor.
-- A receipt is swept only after every grant it carries is terminal or
-- revoked and the retention interval has passed since that terminal
-- instant. Sweeping replaces the receipt with a tombstone kept for one
-- further retention period, so a late replay returns TERMINAL (or the
-- original empty result) and never assigns new work. Sessions are swept
-- only when they hold no live slot, no attempt provenance, and no
-- receipt or tombstone inside retention.

CREATE TABLE moleculeflow.claim_receipt_tombstones (
    worker_id uuid NOT NULL,
    request_id uuid NOT NULL,
    session_id uuid NOT NULL,
    max_jobs integer NOT NULL CHECK (max_jobs BETWEEN 1 AND 8),
    attempt_id uuid,
    disposition text NOT NULL CHECK (disposition IN ('TERMINAL', 'EMPTY')),
    terminal_at timestamptz NOT NULL,
    tombstoned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (worker_id, request_id),
    CHECK ((disposition = 'EMPTY') = (attempt_id IS NULL)),
    CHECK (tombstoned_at >= terminal_at + interval '24 hours'),
    CHECK (expires_at >= tombstoned_at + interval '24 hours'),
    FOREIGN KEY (worker_id, session_id)
        REFERENCES moleculeflow.worker_sessions (worker_id, session_id),
    FOREIGN KEY (worker_id, session_id, attempt_id)
        REFERENCES moleculeflow.attempts (worker_id, session_id, id)
);

CREATE INDEX claim_receipts_recorded ON moleculeflow.claim_receipts (recorded_at);
CREATE INDEX claim_receipt_tombstones_expires
    ON moleculeflow.claim_receipt_tombstones (expires_at);
CREATE INDEX worker_sessions_registered
    ON moleculeflow.worker_sessions (registered_at);

CREATE FUNCTION moleculeflow.sweep_retention(
    p_retention interval DEFAULT interval '7 days',
    p_batch integer DEFAULT 500
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    retention interval;
    batch integer;
    candidate record;
    slot moleculeflow.worker_slots%ROWTYPE;
    receipt moleculeflow.claim_receipts%ROWTYPE;
    attempt moleculeflow.attempts%ROWTYPE;
    job moleculeflow.jobs%ROWTYPE;
    instant timestamptz;
    terminal_at timestamptz;
    disposition text;
    receipts_swept integer := 0;
    tombstones_swept integer := 0;
    sessions_swept integer := 0;
BEGIN
    IF session_user <> 'moleculeflow_reconciler' THEN
        RAISE EXCEPTION 'reconciler service login required'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    PERFORM pg_advisory_xact_lock_shared(5579797646051470437);
    -- The 24-hour floor is enforced here, in the database, whatever the
    -- caller configured. Retention above 30 days is clamped likewise.
    retention := least(greatest(coalesce(p_retention, interval '7 days'),
                                interval '24 hours'),
                       interval '30 days');
    batch := least(greatest(coalesce(p_batch, 500), 1), 1000);

    -- Receipts -> tombstones. Candidates are pre-filtered unlocked;
    -- eligibility is re-decided post-lock with a fresh clock sample.
    -- Lock order is canonical: tenant, slot, session, job, attempt,
    -- receipt, budget. Contended rows are skipped for the next run,
    -- which keeps the sweep idempotent and never blocks a claim.
    FOR candidate IN
        SELECT r.worker_id, r.request_id
        FROM moleculeflow.claim_receipts r
        LEFT JOIN moleculeflow.attempts a ON a.id = r.attempt_id
        LEFT JOIN moleculeflow.jobs j ON j.id = a.job_id
        WHERE coalesce(a.ended_at, j.terminal_at, a.attempt_deadline_at,
                       r.recorded_at) + retention <= clock_timestamp()
          AND (r.attempt_id IS NULL OR a.ended_at IS NOT NULL
               OR j.terminal_at IS NOT NULL
               OR a.attempt_deadline_at + retention <= clock_timestamp())
        ORDER BY r.recorded_at, r.worker_id, r.request_id
        LIMIT batch
    LOOP
        BEGIN
            SELECT a.* INTO attempt FROM moleculeflow.attempts a
                JOIN moleculeflow.claim_receipts r ON r.attempt_id = a.id
                WHERE r.worker_id = candidate.worker_id
                  AND r.request_id = candidate.request_id;
            IF FOUND THEN
                PERFORM FROM moleculeflow.tenants
                    WHERE id = attempt.tenant_id FOR NO KEY UPDATE SKIP LOCKED;
                IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            END IF;
            SELECT s.* INTO slot FROM moleculeflow.worker_slots s
                WHERE s.worker_id = candidate.worker_id FOR UPDATE SKIP LOCKED;
            IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            SELECT r.* INTO receipt FROM moleculeflow.claim_receipts r
                WHERE r.worker_id = candidate.worker_id
                  AND r.request_id = candidate.request_id;
            IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            PERFORM FROM moleculeflow.worker_sessions
                WHERE worker_id = receipt.worker_id
                  AND session_id = receipt.session_id FOR SHARE SKIP LOCKED;
            IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            IF receipt.attempt_id IS NOT NULL THEN
                SELECT j.* INTO job FROM moleculeflow.jobs j
                    WHERE j.id = attempt.job_id FOR SHARE SKIP LOCKED;
                IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
                SELECT a.* INTO attempt FROM moleculeflow.attempts a
                    WHERE a.id = receipt.attempt_id FOR SHARE SKIP LOCKED;
                IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            END IF;
            SELECT r.* INTO receipt FROM moleculeflow.claim_receipts r
                WHERE r.worker_id = candidate.worker_id
                  AND r.request_id = candidate.request_id FOR UPDATE SKIP LOCKED;
            IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            instant := clock_timestamp();
            IF receipt.attempt_id IS NULL THEN
                terminal_at := receipt.recorded_at;
                disposition := 'EMPTY';
            ELSIF job.terminal_at IS NOT NULL THEN
                terminal_at := coalesce(attempt.ended_at, job.terminal_at);
                disposition := 'TERMINAL';
            ELSIF attempt.ended_at IS NOT NULL THEN
                terminal_at := attempt.ended_at;
                disposition := 'TERMINAL';
            ELSIF instant >= attempt.attempt_deadline_at THEN
                -- Authority is gone for good: renewal and commit both
                -- reject past the deadline, so the grant is revoked.
                terminal_at := attempt.attempt_deadline_at;
                disposition := 'TERMINAL';
            ELSE
                RAISE SQLSTATE 'MF002';
            END IF;
            IF terminal_at + retention > instant THEN
                RAISE SQLSTATE 'MF002';
            END IF;
            INSERT INTO moleculeflow.claim_receipt_tombstones
                (worker_id, request_id, session_id, max_jobs, attempt_id,
                 disposition, terminal_at, tombstoned_at, expires_at)
                VALUES (receipt.worker_id, receipt.request_id, receipt.session_id,
                        receipt.max_jobs, receipt.attempt_id, disposition,
                        terminal_at, instant, instant + retention)
                ON CONFLICT (worker_id, request_id) DO NOTHING;
            DELETE FROM moleculeflow.claim_receipts
                WHERE worker_id = receipt.worker_id
                  AND request_id = receipt.request_id;
            PERFORM FROM moleculeflow.claim_receipt_budget FOR UPDATE;
            UPDATE moleculeflow.claim_receipt_budget
                SET used = greatest(used - 1, 0);
            receipts_swept := receipts_swept + 1;
        EXCEPTION WHEN SQLSTATE 'MF002' THEN
            NULL;
        END;
    END LOOP;

    -- Expired tombstones. Deleted under the slot lock so a concurrent
    -- replay serializes: it either sees the tombstone or the retention
    -- window has fully closed.
    FOR candidate IN
        SELECT t.worker_id, t.request_id
        FROM moleculeflow.claim_receipt_tombstones t
        WHERE t.expires_at <= clock_timestamp()
        ORDER BY t.expires_at, t.worker_id, t.request_id
        LIMIT batch
    LOOP
        BEGIN
            SELECT s.* INTO slot FROM moleculeflow.worker_slots s
                WHERE s.worker_id = candidate.worker_id FOR UPDATE SKIP LOCKED;
            IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            DELETE FROM moleculeflow.claim_receipt_tombstones
                WHERE worker_id = candidate.worker_id
                  AND request_id = candidate.request_id
                  AND expires_at <= clock_timestamp();
            IF FOUND THEN
                tombstones_swept := tombstones_swept + 1;
            END IF;
        EXCEPTION WHEN SQLSTATE 'MF002' THEN
            NULL;
        END;
    END LOOP;

    -- Sessions with no live slot, no attempt provenance, and no receipt
    -- or tombstone inside retention. Sessions that ran attempts are
    -- provenance and are retained with them.
    FOR candidate IN
        SELECT s.worker_id, s.session_id
        FROM moleculeflow.worker_sessions s
        JOIN moleculeflow.worker_slots w ON w.worker_id = s.worker_id
        WHERE w.current_session_id IS DISTINCT FROM s.session_id
          AND s.registered_at + retention <= clock_timestamp()
          AND NOT EXISTS (SELECT FROM moleculeflow.attempts a
                          WHERE a.worker_id = s.worker_id
                            AND a.session_id = s.session_id)
          AND NOT EXISTS (SELECT FROM moleculeflow.claim_receipts r
                          WHERE r.worker_id = s.worker_id
                            AND r.session_id = s.session_id)
          AND NOT EXISTS (SELECT FROM moleculeflow.claim_receipt_tombstones t
                          WHERE t.worker_id = s.worker_id
                            AND t.session_id = s.session_id)
        ORDER BY s.registered_at, s.worker_id, s.session_id
        LIMIT batch
    LOOP
        BEGIN
            SELECT s.* INTO slot FROM moleculeflow.worker_slots s
                WHERE s.worker_id = candidate.worker_id FOR UPDATE SKIP LOCKED;
            IF NOT FOUND THEN RAISE SQLSTATE 'MF002'; END IF;
            IF slot.current_session_id = candidate.session_id THEN
                RAISE SQLSTATE 'MF002';
            END IF;
            DELETE FROM moleculeflow.worker_sessions s
                WHERE s.worker_id = candidate.worker_id
                  AND s.session_id = candidate.session_id
                  AND s.registered_at + retention <= clock_timestamp()
                  AND NOT EXISTS (SELECT FROM moleculeflow.attempts a
                                  WHERE a.worker_id = s.worker_id
                                    AND a.session_id = s.session_id)
                  AND NOT EXISTS (SELECT FROM moleculeflow.claim_receipts r
                                  WHERE r.worker_id = s.worker_id
                                    AND r.session_id = s.session_id)
                  AND NOT EXISTS (SELECT FROM moleculeflow.claim_receipt_tombstones t
                                  WHERE t.worker_id = s.worker_id
                                    AND t.session_id = s.session_id);
            IF FOUND THEN
                sessions_swept := sessions_swept + 1;
            END IF;
        EXCEPTION WHEN SQLSTATE 'MF002' THEN
            NULL;
        END;
    END LOOP;

    RETURN jsonb_build_object(
        'receipts_swept', receipts_swept,
        'tombstones_swept', tombstones_swept,
        'sessions_swept', sessions_swept,
        'retention_seconds', extract(epoch FROM retention)::bigint);
END;
$$;

CREATE OR REPLACE FUNCTION moleculeflow.claim_worker(
    p_credential bytea, p_session uuid, p_epoch bigint, p_slot uuid, p_request uuid, p_max integer
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    slot moleculeflow.worker_slots%ROWTYPE;
    identity moleculeflow.worker_sessions%ROWTYPE;
    receipt moleculeflow.claim_receipts%ROWTYPE;
    tombstone moleculeflow.claim_receipt_tombstones%ROWTYPE;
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
              AND NOT EXISTS (SELECT FROM moleculeflow.claim_receipt_tombstones t
                              WHERE t.worker_id = slot.worker_id AND t.request_id = p_request)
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

            -- Retention tombstone: an old request ID never assigns new
            -- work. Checked under the slot lock, which the sweeper also
            -- holds while converting a receipt, so claim and sweep
            -- serialize on this decision.
            SELECT t.* INTO tombstone FROM moleculeflow.claim_receipt_tombstones t
                WHERE t.worker_id = slot.worker_id AND t.request_id = p_request;
            IF FOUND THEN
                IF tombstone.session_id <> p_session THEN RETURN '"STALE_LEASE"'::jsonb; END IF;
                IF tombstone.max_jobs <> p_max THEN RETURN '"IDEMPOTENCY_CONFLICT"'::jsonb; END IF;
                IF tombstone.attempt_id IS NULL THEN
                    RETURN moleculeflow.worker_claim_response(p_request, clock_timestamp(),
                                                              NULL, p_epoch, NULL);
                END IF;
                SELECT a.* INTO attempt FROM moleculeflow.attempts a
                WHERE a.id = tombstone.attempt_id AND a.worker_id = slot.worker_id
                  AND a.session_id = p_session AND a.slot_id = p_slot
                FOR SHARE;
                IF NOT FOUND THEN RETURN '"FORBIDDEN"'::jsonb; END IF;
                -- Revalidate authorization exactly as the receipt branch
                -- does: a tombstone must not resurrect a grant identity
                -- for a tenant or pool mapping that has been revoked.
                SELECT * INTO tenant FROM moleculeflow.tenants
                    WHERE id = attempt.tenant_id AND active FOR NO KEY UPDATE;
                IF NOT FOUND THEN RETURN '"FORBIDDEN"'::jsonb; END IF;
                PERFORM FROM moleculeflow.worker_pool_tenants
                    WHERE tenant_id = attempt.tenant_id AND pool = slot.pool
                    FOR SHARE;
                IF NOT FOUND THEN RETURN '"FORBIDDEN"'::jsonb; END IF;
                RETURN moleculeflow.worker_claim_response(
                    p_request, clock_timestamp(), attempt, p_epoch, 'TERMINAL');
            END IF;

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
REVOKE ALL ON FUNCTION moleculeflow.sweep_retention(interval, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION moleculeflow.sweep_retention(interval, integer)
    TO moleculeflow_reconciler;
