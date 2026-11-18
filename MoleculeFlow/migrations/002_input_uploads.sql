CREATE TABLE moleculeflow.input_uploads (
    artifact_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    endpoint_major integer NOT NULL DEFAULT 1 CHECK (endpoint_major = 1),
    key text NOT NULL CHECK (length(key) BETWEEN 1 AND 128 AND key COLLATE "C" ~ '^[!-~]+$'),
    writer_token uuid NOT NULL,
    writer_deadline timestamptz NOT NULL,
    reclaim_after timestamptz NOT NULL CHECK (reclaim_after >= writer_deadline + interval '24 hours'),
    superseded_at timestamptz,
    tombstoned_at timestamptz,
    reclaimed_at timestamptz,
    staging_started_at timestamptz,
    abandoned_at timestamptz,
    CHECK (superseded_at IS NULL OR tombstoned_at IS NOT NULL),
    CHECK (reclaimed_at IS NULL OR (tombstoned_at IS NOT NULL AND reclaimed_at >= reclaim_after)),
    CHECK (abandoned_at IS NULL OR
        (staging_started_at IS NULL AND reclaimed_at IS NULL AND abandoned_at = tombstoned_at)),
    FOREIGN KEY (tenant_id, artifact_id) REFERENCES moleculeflow.artifacts (tenant_id, id)
);

CREATE UNIQUE INDEX input_uploads_current_key
    ON moleculeflow.input_uploads (tenant_id, endpoint_major, key) WHERE superseded_at IS NULL;
CREATE INDEX input_uploads_expiry
    ON moleculeflow.input_uploads (writer_deadline, artifact_id)
    WHERE reclaimed_at IS NULL AND abandoned_at IS NULL;
CREATE INDEX input_uploads_reclamation
    ON moleculeflow.input_uploads (reclaim_after, artifact_id)
    WHERE tombstoned_at IS NOT NULL AND reclaimed_at IS NULL AND abandoned_at IS NULL;

CREATE TABLE moleculeflow.input_admission_policy (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    limits bigint[] NOT NULL CHECK (
        coalesce(array_dims(limits) = '[1:7]', false)
        AND array_position(limits, NULL::bigint) IS NULL
        AND limits[1] BETWEEN 1 AND 67108864
        AND limits[2] BETWEEN 0 AND 68719476736
        AND limits[3] BETWEEN 1 AND 64
        AND limits[4] BETWEEN 1 AND 128
        AND limits[5] BETWEEN 0 AND 68719476736
        AND limits[6] BETWEEN 1 AND 300
        AND limits[7] BETWEEN 86400 AND 2592000
    )
);

CREATE FUNCTION moleculeflow.reserve_input(
    owner_id uuid, identity uuid, writer uuid, request_key text, policy bigint[],
    media text DEFAULT 'application/octet-stream'
) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    tenant_limit bigint;
    prior record;
    configured bigint[];
    usage record;
    instant timestamptz;
    deadline timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(5579797646051470437);
    PERFORM pg_advisory_xact_lock(5579797645480850481);
    SELECT max_artifact_bytes INTO tenant_limit FROM moleculeflow.tenants
        WHERE id = owner_id AND active FOR NO KEY UPDATE;
    IF NOT FOUND THEN RETURN 403; END IF;
    SELECT a.id, a.state, u.writer_deadline INTO prior
        FROM moleculeflow.input_uploads u JOIN moleculeflow.artifacts a ON a.id = u.artifact_id
        WHERE u.tenant_id = owner_id AND u.endpoint_major = 1
            AND u.key = request_key AND u.superseded_at IS NULL
        FOR UPDATE OF a, u;
    instant := clock_timestamp();
    IF prior.state = 'VERIFIED'
        OR (prior.state = 'RESERVED' AND prior.writer_deadline > instant) THEN
        RETURN 409;
    END IF;
    IF media IS DISTINCT FROM 'application/octet-stream' THEN RETURN 415; END IF;
    SELECT limits INTO configured FROM moleculeflow.input_admission_policy
        WHERE singleton;
    IF FOUND AND configured IS DISTINCT FROM policy THEN RETURN 503; END IF;
    SELECT coalesce(sum(a.size_bytes), 0) AS global_bytes,
        coalesce(sum(a.size_bytes) FILTER (WHERE a.tenant_id = owner_id), 0) AS tenant_bytes,
        count(*) FILTER (WHERE a.state = 'RESERVED' AND u.writer_deadline > instant)
            AS global_active,
        count(*) FILTER (WHERE a.state = 'RESERVED' AND u.writer_deadline > instant
            AND a.tenant_id = owner_id) AS tenant_active
    INTO usage
    FROM moleculeflow.artifacts a
        LEFT JOIN moleculeflow.input_uploads u ON u.artifact_id = a.id
    WHERE u.reclaimed_at IS NULL AND u.abandoned_at IS NULL;
    IF usage.tenant_bytes + policy[1] > least(tenant_limit, policy[2])
        OR usage.tenant_active >= policy[3] THEN RETURN 429; END IF;
    IF usage.global_bytes + policy[1] > policy[5]
        OR usage.global_active >= policy[4] THEN RETURN 503; END IF;
    IF prior.state = 'RESERVED' THEN
        IF EXISTS (SELECT 1 FROM moleculeflow.job_inputs
            WHERE tenant_id = owner_id AND artifact_id = prior.id) THEN RETURN 409; END IF;
        UPDATE moleculeflow.artifacts SET state = 'TOMBSTONED' WHERE id = prior.id;
        UPDATE moleculeflow.input_uploads SET tombstoned_at = instant WHERE artifact_id = prior.id;
    END IF;
    IF prior.id IS NOT NULL THEN
        UPDATE moleculeflow.input_uploads SET superseded_at = instant WHERE artifact_id = prior.id;
    END IF;
    INSERT INTO moleculeflow.input_admission_policy (limits) VALUES (policy)
        ON CONFLICT (singleton) DO NOTHING;
    deadline := instant + policy[6] * interval '1 second';
    INSERT INTO moleculeflow.artifacts
        (id, tenant_id, purpose, sha256, size_bytes, media_type, storage_key, state)
        VALUES (identity, owner_id, 'INPUT', repeat('0', 64), policy[1],
            'application/octet-stream', replace(identity::text, '-', ''), 'RESERVED');
    INSERT INTO moleculeflow.input_uploads
        (artifact_id, tenant_id, key, writer_token, writer_deadline, reclaim_after)
        VALUES (identity, owner_id, request_key, writer, deadline,
            deadline + policy[7] * interval '1 second');
    RETURN 201;
END
$$;

CREATE FUNCTION moleculeflow.transition_input(
    owner_id uuid, identity uuid, action text, writer uuid DEFAULT NULL,
    bytes bigint DEFAULT NULL, digest text DEFAULT NULL
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    owner_active boolean;
    item record;
    instant timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(5579797646051470437);
    PERFORM pg_advisory_xact_lock(5579797645480850481);
    SELECT active INTO owner_active FROM moleculeflow.tenants
        WHERE id = owner_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT a.state, a.size_bytes, u.* INTO item FROM moleculeflow.artifacts a
        JOIN moleculeflow.input_uploads u ON (u.tenant_id, u.artifact_id) = (a.tenant_id, a.id)
        WHERE a.tenant_id = owner_id AND a.id = identity AND a.purpose = 'INPUT'
            AND a.storage_key = replace(identity::text, '-', '') AND a.object_version IS NULL
        FOR UPDATE OF a, u;
    IF NOT FOUND OR item.reclaimed_at IS NOT NULL OR item.abandoned_at IS NOT NULL
        OR EXISTS (SELECT 1 FROM moleculeflow.job_inputs
            WHERE tenant_id = owner_id AND artifact_id = identity) THEN RETURN false; END IF;
    instant := clock_timestamp();
    IF item.state <> 'RESERVED' OR item.superseded_at IS NOT NULL
        OR item.tombstoned_at IS NOT NULL THEN RETURN false; END IF;
    IF writer IS DISTINCT FROM item.writer_token THEN RETURN false; END IF;
    IF action = 'abandon' THEN
        IF item.staging_started_at IS NOT NULL THEN RETURN false; END IF;
    ELSE
        IF NOT owner_active OR item.writer_deadline <= instant THEN RETURN false; END IF;
        IF action = 'stage' AND item.staging_started_at IS NULL THEN
            UPDATE moleculeflow.input_uploads SET staging_started_at = instant
                WHERE artifact_id = identity;
            RETURN true;
        ELSIF action = 'finalize' AND item.staging_started_at IS NOT NULL
            AND bytes BETWEEN 0 AND item.size_bytes AND digest ~ '^[a-f0-9]{64}$' THEN
            UPDATE moleculeflow.artifacts SET state = 'VERIFIED', size_bytes = bytes,
                sha256 = digest, verified_at = instant WHERE id = identity;
            RETURN true;
        END IF;
        RETURN false;
    END IF;
    UPDATE moleculeflow.artifacts SET state = 'TOMBSTONED' WHERE id = identity;
    UPDATE moleculeflow.input_uploads SET tombstoned_at = instant,
        abandoned_at = CASE WHEN action = 'abandon' THEN instant END WHERE artifact_id = identity;
    RETURN true;
END
$$;

CREATE FUNCTION moleculeflow.reconcile_input(owner_id uuid, identity uuid, action text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    item record;
    instant timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(5579797646051470437);
    PERFORM pg_advisory_xact_lock(5579797645480850481);
    PERFORM 1 FROM moleculeflow.tenants WHERE id = owner_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT a.state, u.* INTO item FROM moleculeflow.artifacts a
        JOIN moleculeflow.input_uploads u ON (u.tenant_id, u.artifact_id) = (a.tenant_id, a.id)
        WHERE a.tenant_id = owner_id AND a.id = identity AND a.purpose = 'INPUT'
            AND a.storage_key = replace(identity::text, '-', '') AND a.object_version IS NULL
        FOR UPDATE OF a, u;
    IF NOT FOUND OR item.reclaimed_at IS NOT NULL OR item.abandoned_at IS NOT NULL
        OR EXISTS (SELECT 1 FROM moleculeflow.job_inputs
            WHERE tenant_id = owner_id AND artifact_id = identity) THEN RETURN false; END IF;
    instant := clock_timestamp();
    IF action = 'expire' AND item.state = 'RESERVED' AND item.superseded_at IS NULL
        AND item.tombstoned_at IS NULL AND item.writer_deadline <= instant THEN
        UPDATE moleculeflow.artifacts SET state = 'TOMBSTONED' WHERE id = identity;
        UPDATE moleculeflow.input_uploads SET tombstoned_at = instant WHERE artifact_id = identity;
    ELSIF action = 'reclaim' AND item.state = 'TOMBSTONED'
        AND item.tombstoned_at IS NOT NULL AND item.reclaim_after <= instant THEN
        UPDATE moleculeflow.input_uploads SET reclaimed_at = instant WHERE artifact_id = identity;
    ELSE
        RETURN false;
    END IF;
    RETURN true;
END
$$;

GRANT USAGE ON SCHEMA moleculeflow, moleculeflow_meta TO moleculeflow_artifact;
GRANT SELECT ON moleculeflow_meta.schema_migrations TO moleculeflow_artifact;
GRANT SELECT ON moleculeflow.artifacts, moleculeflow.input_admission_policy TO moleculeflow_artifact;
GRANT SELECT (artifact_id, tenant_id, endpoint_major, key, writer_deadline, reclaim_after,
    superseded_at, tombstoned_at, reclaimed_at, staging_started_at, abandoned_at)
    ON moleculeflow.input_uploads TO moleculeflow_artifact;
GRANT SELECT (id, active) ON moleculeflow.tenants TO moleculeflow_artifact;
GRANT SELECT (tenant_id, artifact_id) ON moleculeflow.job_inputs TO moleculeflow_artifact;
REVOKE ALL ON FUNCTION moleculeflow.reserve_input(uuid, uuid, uuid, text, bigint[], text),
    moleculeflow.transition_input(uuid, uuid, text, uuid, bigint, text),
    moleculeflow.reconcile_input(uuid, uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION moleculeflow.reserve_input(uuid, uuid, uuid, text, bigint[], text),
    moleculeflow.transition_input(uuid, uuid, text, uuid, bigint, text) TO moleculeflow_artifact;

GRANT USAGE ON SCHEMA moleculeflow, moleculeflow_meta TO moleculeflow_reconciler;
GRANT SELECT ON moleculeflow_meta.schema_migrations TO moleculeflow_reconciler;
GRANT SELECT (id, tenant_id, purpose, state, storage_key, object_version)
    ON moleculeflow.artifacts TO moleculeflow_reconciler;
GRANT SELECT (artifact_id, tenant_id, writer_deadline, reclaim_after,
    tombstoned_at, reclaimed_at, abandoned_at) ON moleculeflow.input_uploads TO moleculeflow_reconciler;
GRANT SELECT (tenant_id, artifact_id) ON moleculeflow.job_inputs TO moleculeflow_reconciler;
GRANT EXECUTE ON FUNCTION moleculeflow.reconcile_input(uuid, uuid, text) TO moleculeflow_reconciler;
