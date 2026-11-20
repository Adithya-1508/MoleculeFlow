CREATE INDEX jobs_tenant_state_listing
    ON moleculeflow.jobs (tenant_id, state, created_at DESC, id DESC);

CREATE FUNCTION moleculeflow.cancel_queued_job(p_tenant uuid, p_job uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    current_state text;
    cancelled_at timestamptz;
BEGIN
    -- Same database-scoped lock as moleculeflow.migrations.MIGRATION_LOCK.
    IF NOT pg_try_advisory_xact_lock_shared(5579797646051470437) THEN
        RAISE EXCEPTION 'migration in progress' USING ERRCODE = 'lock_not_available';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM moleculeflow.lock_tenant(p_tenant) WHERE active
    ) THEN
        RETURN 'FORBIDDEN';
    END IF;

    -- Shared with submission's final admission transaction.
    PERFORM pg_advisory_xact_lock(5579797645479931185);
    SELECT state INTO current_state FROM moleculeflow.jobs
        WHERE tenant_id = p_tenant AND id = p_job FOR UPDATE;
    IF NOT FOUND THEN
        RETURN 'NOT_FOUND';
    ELSIF current_state = 'CANCELLED' THEN
        RETURN 'CANCELLED';
    ELSIF current_state <> 'QUEUED' THEN
        RETURN 'CONFLICT';
    END IF;

    IF current_setting('fsync') <> 'on' OR current_setting('synchronous_commit') <> 'on' THEN
        RAISE EXCEPTION 'durable cancellation requires fsync and synchronous commit';
    END IF;
    cancelled_at := clock_timestamp();
    UPDATE moleculeflow.jobs
        SET state = 'CANCELLED', terminal_at = cancelled_at, updated_at = cancelled_at,
            fence = fence + 1
        WHERE tenant_id = p_tenant AND id = p_job;

    UPDATE moleculeflow.submission_keys
        SET expires_at = greatest(expires_at, cancelled_at + interval '24 hours')
        WHERE tenant_id = p_tenant AND job_id = p_job AND endpoint_major = 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'missing submission key for queued job';
    END IF;

    INSERT INTO moleculeflow.events (id, job_id, event_seq, type, occurred_at, reason, metadata)
        SELECT gen_random_uuid(), p_job, coalesce(max(event_seq), 0) + 1,
            'JOB_CANCELLED', cancelled_at, 'TENANT_CANCELLED',
            jsonb_build_object('actor_tenant_id', p_tenant)
        FROM moleculeflow.events WHERE job_id = p_job;
    RETURN 'CANCELLED';
END;
$$;

REVOKE ALL ON FUNCTION moleculeflow.cancel_queued_job(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION moleculeflow.cancel_queued_job(uuid, uuid) TO moleculeflow_submission;
GRANT SELECT (id, active) ON moleculeflow.tenants TO moleculeflow_submission;
