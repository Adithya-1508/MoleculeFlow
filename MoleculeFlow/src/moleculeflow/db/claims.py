import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from moleculeflow.migrations import MigrationError
from src.moleculeflow.db.submission import Cursor, Pool, SubmissionError
from src.moleculeflow.db.transitions import transaction
from src.moleculeflow.submission_manifest import canonical_bytes

BIGINT_MAX = 9223372036854775807
Row = dict[str, Any]
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


def forbidden() -> SubmissionError:
    return SubmissionError(403, "FORBIDDEN", "Worker operation is not allowed.")


def stale() -> SubmissionError:
    return SubmissionError(409, "STALE_LEASE", "Worker authority is stale.")


def conflict() -> SubmissionError:
    return SubmissionError(409, "IDEMPOTENCY_CONFLICT", "Request identity conflicts.")


def exhausted() -> SubmissionError:
    return SubmissionError(409, "INVALID_STATE", "Worker or job identity is exhausted.")


def utc(instant: datetime) -> str:
    return instant.astimezone(UTC).isoformat().replace("+00:00", "Z")


def capacity(slot: Row) -> dict[str, int]:
    return {
        "cpu_millicores": slot["cpu_millicores"],
        "memory_bytes": slot["memory_bytes"],
        "gpu_count": 0,
        "gpu_memory_bytes": 0,
    }


def fits(required: dict[str, int], approved: dict[str, int]) -> bool:
    return all(required[name] <= limit for name, limit in approved.items())


async def now(cursor: Cursor) -> datetime:
    await cursor.execute("SELECT clock_timestamp() AS instant")
    row = await cursor.fetchone()
    assert row is not None
    instant: datetime = row["instant"]
    return instant


async def require_worker_connection(cursor: Cursor) -> None:
    await cursor.execute(
        "SELECT current_user = 'moleculeflow_worker_api' "
        "AND current_setting('fsync') = 'on' AS authorized"
    )
    row = await cursor.fetchone()
    if row != {"authorized": True}:
        raise MigrationError(
            "worker database connection or durability configuration is invalid"
        )


async def credential_slot(cursor: Cursor, credential: bytes, *, lock: bool) -> Row:
    query = (
        "SELECT * FROM moleculeflow.worker_slots WHERE credential_sha256=%s AND active"
    )
    if lock:
        query += " FOR UPDATE"
    await cursor.execute(query, (credential,))
    slot = await cursor.fetchone()
    if slot is None:
        raise SubmissionError(
            401, "UNAUTHENTICATED", "Valid bearer credentials are required."
        )
    return slot


async def approved_models(cursor: Cursor, worker_id: UUID) -> set[str]:
    await cursor.execute(
        "SELECT model_version_id::text AS id FROM moleculeflow.worker_models "
        "WHERE worker_id=%s",
        (worker_id,),
    )
    return {row["id"] for row in await cursor.fetchall()}


async def register(pool: Pool, credential: bytes, profile: Row) -> Row:
    async with transaction(pool, write=True) as cursor:
        await require_worker_connection(cursor)
        await cursor.execute("SET LOCAL synchronous_commit = 'on'")
        slot = await credential_slot(cursor, credential, lock=True)
        if (
            profile["worker_id"] != str(slot["worker_id"])
            or profile["slot_id"] != str(slot["slot_id"])
            or profile["pool"] != slot["pool"]
            or profile["runtime_sha256"] != slot["runtime_sha256"]
            or not fits(profile["reported_resources"], capacity(slot))
            or not set(profile["model_version_ids"]).issubset(
                await approved_models(cursor, slot["worker_id"])
            )
        ):
            raise forbidden()
        worker = slot["worker_id"]
        await cursor.execute(
            "SELECT session_id, worker_epoch, profile "
            "FROM moleculeflow.worker_sessions "
            "WHERE worker_id=%s AND boot_id=%s",
            (worker, profile["boot_id"]),
        )
        earlier = await cursor.fetchone()
        state = slot["slot_state"]
        if earlier is not None:
            if earlier["profile"] != profile:
                raise conflict()
            session_id, epoch = earlier["session_id"], earlier["worker_epoch"]
        else:
            if slot["worker_epoch"] == BIGINT_MAX:
                raise exhausted()
            session_id, epoch = uuid4(), slot["worker_epoch"] + 1
            if slot["occupant_attempt_id"] is not None:
                state = "QUARANTINED"
            await cursor.execute(
                "INSERT INTO moleculeflow.worker_sessions "
                "(session_id, worker_id, worker_epoch, boot_id, profile) "
                "VALUES (%s,%s,%s,%s,%s)",
                (session_id, worker, epoch, profile["boot_id"], Jsonb(profile)),
            )
            await cursor.execute(
                "UPDATE moleculeflow.worker_slots "
                "SET current_session_id=%s, worker_epoch=%s, slot_state=%s "
                "WHERE slot_id=%s",
                (session_id, epoch, state, slot["slot_id"]),
            )
        return {
            "worker_id": str(worker),
            "worker_session_id": str(session_id),
            "worker_epoch": str(epoch),
            "slot_id": str(slot["slot_id"]),
            "slot_state": state,
            "approved_resources": capacity(slot),
            "heartbeat_interval_seconds": 15,
            "server_time": utc(await now(cursor)),
        }


async def receipt(cursor: Cursor, worker: UUID, request_id: UUID) -> Row | None:
    await cursor.execute(
        "SELECT session_id, max_jobs, attempt_id FROM moleculeflow.claim_receipts "
        "WHERE worker_id=%s AND request_id=%s",
        (worker, request_id),
    )
    return await cursor.fetchone()


async def record_receipt(
    cursor: Cursor,
    worker: UUID,
    session_id: UUID,
    request_id: UUID,
    max_jobs: int,
    attempt_id: UUID | None,
) -> None:
    await cursor.execute(
        "INSERT INTO moleculeflow.claim_receipts "
        "(worker_id, session_id, request_id, max_jobs, attempt_id) "
        "VALUES (%s,%s,%s,%s,%s)",
        (worker, session_id, request_id, max_jobs, attempt_id),
    )


async def candidates(
    cursor: Cursor, slot: Row, profile: Row, tenant: UUID | None = None
) -> list[Row]:
    resources = profile["reported_resources"]
    await cursor.execute(
        """
        SELECT j.tenant_id, j.id FROM moleculeflow.jobs j
        JOIN moleculeflow.tenants t
            ON t.id=j.tenant_id AND t.active AND t.max_active_slots > 0
        JOIN moleculeflow.worker_pool_tenants p ON p.tenant_id=j.tenant_id AND p.pool=%s
        JOIN moleculeflow.worker_models m ON m.model_version_id=j.model_version_id
            AND m.worker_id=%s
        CROSS JOIN LATERAL (
            SELECT convert_from(j.manifest_bytes, 'UTF8')::jsonb
                -> 'resources' AS resources
        ) r
        WHERE (%s::uuid IS NULL OR j.tenant_id=%s) AND j.state='QUEUED'
          AND j.current_attempt_id IS NULL AND j.attempt_count < 3
          AND j.available_at <= clock_timestamp()
          AND j.created_at > clock_timestamp() - interval '24 hours'
          AND j.model_version_id=ANY(%s::uuid[])
          AND (r.resources->>'cpu_millicores')::bigint <= %s
          AND (r.resources->>'memory_bytes')::bigint <= %s
          AND (r.resources->>'gpu_count')::bigint = 0
          AND (r.resources->>'gpu_memory_bytes')::bigint = 0
          AND (SELECT count(*) FROM moleculeflow.attempts a
               WHERE a.tenant_id=j.tenant_id AND a.ended_at IS NULL)
                < t.max_active_slots
        ORDER BY j.available_at, j.id LIMIT 64
        """,
        (
            slot["pool"],
            slot["worker_id"],
            tenant,
            tenant,
            profile["model_version_ids"],
            min(slot["cpu_millicores"], resources["cpu_millicores"]),
            min(slot["memory_bytes"], resources["memory_bytes"]),
        ),
    )
    return await cursor.fetchall()


def grant(attempt: Row, epoch: int, disposition: str) -> Row:
    return {
        "attempt_id": str(attempt["id"]),
        "job_id": str(attempt["job_id"]),
        "worker_session_id": str(attempt["session_id"]),
        "worker_epoch": str(epoch),
        "slot_id": str(attempt["slot_id"]),
        "occupant_generation": str(attempt["occupant_generation"]),
        "fence": str(attempt["fence"]),
        "lease_expires_at": utc(attempt["lease_expires_at"]),
        "attempt_deadline_at": utc(attempt["attempt_deadline_at"]),
        "manifest_sha256": attempt["manifest_sha256"],
        "manifest": json.loads(attempt["manifest_bytes"]),
        "disposition": disposition,
    }


def response(request_id: UUID, instant: datetime, grants: list[Row]) -> Row:
    return {
        "request_id": str(request_id),
        "server_time": utc(instant),
        "grants": grants,
        "retry_after_ms": 0 if grants else 1000,
    }


async def replay(
    cursor: Cursor,
    existing: Row,
    slot: Row,
    identity: Row,
    request_id: UUID,
    max_jobs: int,
) -> Row:
    if existing["session_id"] != identity["session_id"]:
        raise stale()
    if existing["max_jobs"] != max_jobs:
        raise conflict()
    if existing["attempt_id"] is None:
        return response(request_id, await now(cursor), [])
    # Replay changes no authority. The locked slot serializes T201's mutations,
    # and the read evaluates the job, attempt and PostgreSQL time together.
    await cursor.execute(
        """
        SELECT a.*, j.state, j.current_attempt_id, j.fence AS job_fence,
            m.model_version_id IS NOT NULL AS model_approved,
            clock_timestamp() AS instant
        FROM moleculeflow.attempts a
        JOIN moleculeflow.jobs j ON j.id=a.job_id AND j.tenant_id=a.tenant_id
        JOIN moleculeflow.worker_pool_tenants p ON p.tenant_id=a.tenant_id AND p.pool=%s
        JOIN moleculeflow.tenants t ON t.id=p.tenant_id AND t.active
        LEFT JOIN moleculeflow.worker_models m
            ON m.worker_id=a.worker_id AND m.model_version_id=j.model_version_id
        WHERE a.id=%s AND a.worker_id=%s AND a.session_id=%s AND a.slot_id=%s
        """,
        (
            slot["pool"],
            existing["attempt_id"],
            slot["worker_id"],
            identity["session_id"],
            slot["slot_id"],
        ),
    )
    attempt = await cursor.fetchone()
    if attempt is None:
        raise forbidden()
    instant = attempt["instant"]
    manifest = json.loads(attempt["manifest_bytes"])
    if attempt["state"] in TERMINAL:
        disposition = "TERMINAL"
    elif (
        slot["current_session_id"] == identity["session_id"]
        and slot["worker_epoch"] == identity["worker_epoch"]
        and slot["slot_state"] == "BUSY"
        and slot["occupant_attempt_id"] == attempt["id"]
        and slot["occupant_generation"] == attempt["occupant_generation"]
        and attempt["state"] == "RUNNING"
        and attempt["current_attempt_id"] == attempt["id"]
        and attempt["job_fence"] == attempt["fence"]
        and attempt["ended_at"] is None
        and instant < min(attempt["lease_expires_at"], attempt["attempt_deadline_at"])
        and attempt["model_approved"]
        and identity["profile"]["pool"] == slot["pool"]
        and manifest["runtime_sha256"] == slot["runtime_sha256"]
        and fits(manifest["resources"], capacity(slot))
    ):
        disposition = "ACTIVE"
    else:
        disposition = "REVOKED"
    return response(
        request_id, instant, [grant(attempt, identity["worker_epoch"], disposition)]
    )


async def allocate(
    cursor: Cursor, slot: Row, identity: Row, tenant: UUID
) -> Row | None:
    profile = identity["profile"]
    choices = await candidates(cursor, slot, profile, tenant)
    if not choices:
        return None
    await cursor.execute(
        "SELECT * FROM moleculeflow.lock_claim_job(%s,%s,%s)",
        (slot["worker_id"], tenant, [choice["id"] for choice in choices]),
    )
    job = await cursor.fetchone()
    if job is None:
        return None
    if job["fence"] == BIGINT_MAX or slot["occupant_generation"] == BIGINT_MAX:
        raise exhausted()

    submission = json.loads(job["manifest_bytes"])
    await cursor.execute(
        "SELECT * FROM moleculeflow.lock_claim_inputs(%s,%s)", (tenant, job["id"])
    )
    artifacts = [
        {
            "artifact_id": str(row["id"]),
            "sha256": row["sha256"],
            "size_bytes": row["size_bytes"],
            "media_type": row["media_type"],
            "kind": "INPUT",
            "status": "VERIFIED",
            "created_at": utc(row["created_at"]),
        }
        for row in await cursor.fetchall()
    ]
    if [
        {key: item[key] for key in ("artifact_id", "sha256")} for item in artifacts
    ] != submission["inputs"]:
        raise MigrationError("claim input provenance differs from the submission")
    job_id = str(job["id"])
    manifest = {
        key: submission[key]
        for key in (
            "model_version_id",
            "model_sha256",
            "adapter_sha256",
            "config",
            "seed",
            "resources",
            "max_runtime_seconds",
        )
    } | {
        "job_id": job_id,
        "runtime_sha256": slot["runtime_sha256"],
        "input_artifacts": artifacts,
        "batch_compatibility_key": sha256(
            canonical_bytes({"job_id": job_id})
        ).hexdigest(),
    }
    contents = canonical_bytes(manifest)
    instant = await now(cursor)
    deadline = instant + timedelta(seconds=manifest["max_runtime_seconds"])
    attempt: Row = {
        "id": uuid4(),
        "tenant_id": tenant,
        "job_id": job["id"],
        "attempt_no": job["attempt_count"] + 1,
        "fence": job["fence"] + 1,
        "worker_id": slot["worker_id"],
        "session_id": identity["session_id"],
        "slot_id": slot["slot_id"],
        "occupant_generation": slot["occupant_generation"] + 1,
        "started_at": instant,
        "lease_expires_at": min(instant + timedelta(seconds=60), deadline),
        "attempt_deadline_at": deadline,
        "manifest_bytes": contents,
        "manifest_sha256": sha256(contents).hexdigest(),
    }
    await cursor.execute(
        """
        INSERT INTO moleculeflow.attempts
            (id, tenant_id, job_id, attempt_no, fence, worker_id, session_id, slot_id,
             occupant_generation, started_at, lease_expires_at, attempt_deadline_at,
             manifest_bytes, manifest_sha256)
        VALUES (%(id)s,%(tenant_id)s,%(job_id)s,%(attempt_no)s,%(fence)s,%(worker_id)s,
                %(session_id)s,%(slot_id)s,%(occupant_generation)s,%(started_at)s,
                %(lease_expires_at)s,%(attempt_deadline_at)s,%(manifest_bytes)s,
                %(manifest_sha256)s)
        """,
        attempt,
    )
    await cursor.execute(
        "UPDATE moleculeflow.worker_slots "
        "SET slot_state='BUSY', occupant_generation=%s, "
        "occupant_attempt_id=%s WHERE slot_id=%s",
        (attempt["occupant_generation"], attempt["id"], slot["slot_id"]),
    )
    await cursor.execute(
        "SELECT moleculeflow.advance_worker_claim(%s)", (attempt["id"],)
    )
    return attempt


async def claim(
    pool: Pool,
    credential: bytes,
    session_id: UUID,
    epoch: int,
    slot_id: UUID,
    request_id: UUID,
    max_jobs: int,
) -> Row:
    async with transaction(pool, write=True) as cursor:
        await require_worker_connection(cursor)
        await cursor.execute("SET LOCAL synchronous_commit = 'on'")
        hint = await credential_slot(cursor, credential, lock=False)
        if hint["slot_id"] != slot_id:
            raise forbidden()
        await cursor.execute(
            "SELECT session_id, worker_epoch, profile "
            "FROM moleculeflow.worker_sessions "
            "WHERE worker_id=%s AND session_id=%s AND worker_epoch=%s",
            (hint["worker_id"], session_id, epoch),
        )
        identity = await cursor.fetchone()
        if identity is None:
            raise stale()
        tenant = None
        worker = hint["worker_id"]
        if (
            hint["current_session_id"] == session_id
            and hint["slot_state"] == "IDLE"
            and await receipt(cursor, worker, request_id) is None
        ):
            queued = await candidates(cursor, hint, identity["profile"])
            if queued:
                await cursor.execute(
                    "SELECT id FROM moleculeflow.lock_tenant(%s) WHERE active",
                    (queued[0]["tenant_id"],),
                )
                locked = await cursor.fetchone()
                if locked is not None:
                    tenant = locked["id"]

        slot = await credential_slot(cursor, credential, lock=True)
        if slot["slot_id"] != slot_id or slot["worker_id"] != worker:
            raise forbidden()
        existing = await receipt(cursor, worker, request_id)
        if existing is not None:
            return await replay(cursor, existing, slot, identity, request_id, max_jobs)
        if slot["current_session_id"] != session_id or slot["worker_epoch"] != epoch:
            raise stale()
        if slot["slot_state"] != "IDLE" or slot["occupant_attempt_id"] is not None:
            raise SubmissionError(
                409, "INVALID_STATE", "The worker slot is unavailable."
            )
        if (
            identity["profile"]["runtime_sha256"] != slot["runtime_sha256"]
            or identity["profile"]["pool"] != slot["pool"]
        ):
            raise forbidden()
        if slot["occupant_generation"] == BIGINT_MAX:
            raise exhausted()

        attempt = (
            await allocate(cursor, slot, identity, tenant)
            if tenant is not None
            else None
        )
        await record_receipt(
            cursor,
            worker,
            session_id,
            request_id,
            max_jobs,
            attempt["id"] if attempt is not None else None,
        )
        if attempt is None:
            return response(request_id, await now(cursor), [])
        return response(
            request_id, attempt["started_at"], [grant(attempt, epoch, "ACTIVE")]
        )
