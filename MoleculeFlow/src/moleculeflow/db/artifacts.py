from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from psycopg.rows import dict_row

from moleculeflow import migrations
from moleculeflow.settings import Settings
from src.moleculeflow.db.submission import (
    UNAVAILABLE,
    Cursor,
    Pool,
    SubmissionError,
    utc_timestamp,
)

MEDIA_TYPE = "application/octet-stream"
GLOBAL_ARTIFACT_LOCK = 0x4D6F6C6541727431
RECEIPT = """
    SELECT a.*, u.writer_deadline, u.superseded_at, u.reclaim_after, u.reclaimed_at
    FROM moleculeflow.input_uploads u
    JOIN moleculeflow.artifacts a ON (a.tenant_id, a.id) = (u.tenant_id, u.artifact_id)
"""
UNREFERENCED = """
    NOT EXISTS (SELECT 1 FROM moleculeflow.job_inputs i
    WHERE (i.tenant_id, i.artifact_id) = (a.tenant_id, a.id))
"""


@asynccontextmanager
async def transaction(pool: Pool, *, write: bool = False) -> AsyncIterator[Cursor]:
    async with pool.connection() as conn, conn.transaction():
        mode = "READ WRITE" if write else "READ ONLY"
        await conn.execute(f"SET TRANSACTION ISOLATION LEVEL READ COMMITTED {mode}")
        await conn.execute("SET LOCAL search_path = pg_catalog")
        await conn.execute("SET LOCAL lock_timeout = '1s'")
        await conn.execute("SET LOCAL statement_timeout = '2s'")
        lock = await conn.execute(
            "SELECT pg_try_advisory_xact_lock_shared(%s)", (migrations.MIGRATION_LOCK,)
        )
        if await lock.fetchone() != (True,):
            raise migrations.MigrationError("migration in progress")
        history = await conn.execute(migrations.READ_LEDGER)
        migrations.validate_history(await history.fetchall())
        if write:
            fsync = await conn.execute("SHOW fsync")
            if await fsync.fetchone() != ("on",):
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            await conn.execute("SET LOCAL synchronous_commit = 'on'")
            await conn.execute(
                "SELECT pg_advisory_xact_lock(%s)", (GLOBAL_ARTIFACT_LOCK,)
            )
        async with conn.cursor(row_factory=dict_row) as cursor:
            yield cursor


def response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_id": str(row["id"]),
        "sha256": row["sha256"],
        "size_bytes": row["size_bytes"],
        "media_type": row["media_type"],
        "kind": row["purpose"],
        "status": row["state"],
        "created_at": utc_timestamp(row["created_at"]),
    }


async def lock_tenant(cursor: Cursor, tenant: UUID) -> dict[str, Any] | None:
    await cursor.execute("SELECT * FROM moleculeflow.lock_tenant(%s)", (tenant,))
    return await cursor.fetchone()


async def database_time(cursor: Cursor) -> datetime:
    await cursor.execute("SELECT clock_timestamp() AS now")
    return cast(datetime, (await cursor.fetchone() or {})["now"])


async def reserve(
    pool: Pool,
    config: Settings,
    tenant: UUID,
    key: str,
    media: str,
    acquire_stream: Callable[[], Awaitable[None]],
) -> UUID | dict[str, Any]:
    async with transaction(pool, write=True) as cursor:
        owner = await lock_tenant(cursor, tenant)
        if owner is None or not owner["active"]:
            raise SubmissionError(403, "FORBIDDEN", "Artifact upload is not allowed.")
        await cursor.execute(
            RECEIPT + " WHERE u.tenant_id = %s AND u.endpoint_major = 1"
            " AND u.key = %s AND u.superseded_at IS NULL FOR UPDATE OF a, u",
            (tenant, key),
        )
        receipt = await cursor.fetchone()
        now = await database_time(cursor)
        if receipt is not None:
            if receipt["state"] == "VERIFIED":
                await acquire_stream()
                return receipt
            if receipt["state"] == "RESERVED" and receipt["writer_deadline"] > now:
                raise SubmissionError(409, "CONFLICT", "Upload key is in progress.")
        if media != MEDIA_TYPE:
            raise SubmissionError(
                415, "UNSUPPORTED_MEDIA_TYPE", "Unsupported artifact type."
            )
        await cursor.execute(
            """
            SELECT coalesce(sum(a.size_bytes), 0) AS total_bytes,
              coalesce(sum(a.size_bytes) FILTER (WHERE a.tenant_id = %s), 0)
                AS tenant_bytes,
              count(*) FILTER (WHERE a.state = 'RESERVED' AND u.writer_deadline > %s)
                AS total_active,
              count(*) FILTER (WHERE a.state = 'RESERVED' AND u.writer_deadline > %s
                AND a.tenant_id = %s) AS tenant_active
            FROM moleculeflow.artifacts a LEFT JOIN moleculeflow.input_uploads u
              ON u.artifact_id = a.id
            WHERE u.reclaimed_at IS NULL
            """,
            (tenant, now, now, tenant),
        )
        usage = await cursor.fetchone()
        assert usage is not None
        maximum = config.max_input_bytes
        if (
            usage["tenant_bytes"] + maximum
            > min(owner["max_artifact_bytes"], config.tenant_artifact_bytes)
            or usage["tenant_active"] >= config.tenant_upload_reservations
        ):
            raise SubmissionError(
                429, "QUOTA_EXCEEDED", "Artifact tenant limit reached."
            )
        if (
            usage["total_bytes"] + maximum > config.global_artifact_bytes
            or usage["total_active"] >= config.global_upload_reservations
        ):
            raise SubmissionError(503, "OVERLOADED", "Artifact admission is busy.")
        await acquire_stream()
        if receipt is not None:
            if receipt["state"] == "RESERVED" and not await tombstone(
                cursor, tenant, receipt["id"], now
            ):
                raise SubmissionError(409, "CONFLICT", "Upload key is unavailable.")
            await cursor.execute(
                "UPDATE moleculeflow.input_uploads SET superseded_at = %s"
                " WHERE artifact_id = %s",
                (now, receipt["id"]),
            )
        artifact_id = uuid4()
        deadline = now + timedelta(seconds=config.artifact_timeout_seconds)
        await cursor.execute(
            """
            INSERT INTO moleculeflow.artifacts
                (id, tenant_id, purpose, sha256, size_bytes, media_type,
                 storage_key, state)
            VALUES (%s, %s, 'INPUT', %s, %s, %s, %s, 'RESERVED')
            """,
            (artifact_id, tenant, "0" * 64, maximum, media, artifact_id.hex),
        )
        await cursor.execute(
            """
            INSERT INTO moleculeflow.input_uploads
                (artifact_id, tenant_id, key, writer_deadline, reclaim_after)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                artifact_id,
                tenant,
                key,
                deadline,
                deadline + timedelta(seconds=config.artifact_cleanup_grace_seconds),
            ),
        )
        return artifact_id


def live(receipt: dict[str, Any] | None, now: datetime, artifact_id: UUID) -> bool:
    return (
        receipt is not None
        and receipt["purpose"] == "INPUT"
        and receipt["state"] == "RESERVED"
        and receipt["storage_key"] == artifact_id.hex
        and receipt["object_version"] is None
        and receipt["superseded_at"] is None
        and receipt["writer_deadline"] > now
    )


def expired() -> SubmissionError:
    return SubmissionError(409, "CONFLICT", "Upload reservation is no longer active.")


async def check_writer(pool: Pool, tenant: UUID, artifact_id: UUID) -> int:
    async with transaction(pool) as cursor:
        await cursor.execute(
            RECEIPT + " WHERE u.tenant_id = %s AND u.artifact_id = %s",
            (tenant, artifact_id),
        )
        receipt = await cursor.fetchone()
        if not live(receipt, await database_time(cursor), artifact_id):
            raise expired()
        await cursor.execute(
            """
            SELECT coalesce(sum(a.size_bytes), 0) AS pending_bytes
            FROM moleculeflow.input_uploads u
            JOIN moleculeflow.artifacts a ON a.id = u.artifact_id
            WHERE u.reclaimed_at IS NULL AND a.state IN ('RESERVED', 'TOMBSTONED')
            """
        )
        pending = await cursor.fetchone()
        assert pending is not None
        return int(pending["pending_bytes"])


async def finalize(
    pool: Pool, tenant: UUID, artifact_id: UUID, size: int, digest: str
) -> dict[str, Any]:
    async with transaction(pool, write=True) as cursor:
        owner = await lock_tenant(cursor, tenant)
        await cursor.execute(
            RECEIPT
            + " WHERE u.tenant_id = %s AND u.artifact_id = %s FOR UPDATE OF a, u",
            (tenant, artifact_id),
        )
        receipt = await cursor.fetchone()
        now = await database_time(cursor)
        if (
            owner is None
            or not owner["active"]
            or receipt is None
            or not live(receipt, now, artifact_id)
            or size > receipt["size_bytes"]
        ):
            raise expired()
        await cursor.execute(
            "UPDATE moleculeflow.artifacts SET state = 'VERIFIED', size_bytes = %s,"
            " sha256 = %s, verified_at = %s"
            " WHERE tenant_id = %s AND id = %s RETURNING *",
            (size, digest, now, tenant, artifact_id),
        )
        row = await cursor.fetchone()
        assert row is not None
        return response(row)


async def verified(pool: Pool, tenant: UUID, artifact_id: UUID) -> dict[str, Any]:
    async with transaction(pool) as cursor:
        await cursor.execute(
            "SELECT a.* FROM moleculeflow.artifacts a JOIN moleculeflow.tenants t"
            " ON t.id = a.tenant_id WHERE a.tenant_id = %s AND a.id = %s"
            " AND a.purpose = 'INPUT' AND a.state = 'VERIFIED' AND t.active",
            (tenant, artifact_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise SubmissionError(404, "NOT_FOUND", "Artifact is unavailable.")
        return row


async def tombstone(
    cursor: Cursor, tenant: UUID, artifact_id: UUID, now: datetime
) -> bool:
    await cursor.execute(
        "UPDATE moleculeflow.artifacts a SET state = 'TOMBSTONED'"
        " WHERE a.tenant_id = %s AND a.id = %s AND a.purpose = 'INPUT'"
        " AND a.state = 'RESERVED' AND " + UNREFERENCED + " RETURNING id",
        (tenant, artifact_id),
    )
    if await cursor.fetchone() is None:
        return False
    await cursor.execute(
        "UPDATE moleculeflow.input_uploads SET tombstoned_at = %s"
        " WHERE artifact_id = %s",
        (now, artifact_id),
    )
    return True


async def cleanup_candidates(pool: Pool) -> list[dict[str, Any]]:
    async with transaction(pool) as cursor:
        await cursor.execute(
            "SELECT a.tenant_id, a.id FROM moleculeflow.input_uploads u"
            " JOIN moleculeflow.artifacts a ON a.id = u.artifact_id"
            " WHERE u.reclaimed_at IS NULL AND a.purpose = 'INPUT'"
            " AND ((a.state = 'RESERVED'"
            " AND u.writer_deadline <= statement_timestamp())"
            " OR (a.state = 'TOMBSTONED' AND u.reclaim_after <= statement_timestamp()))"
            " AND "
            + UNREFERENCED
            + " ORDER BY (a.state = 'TOMBSTONED') DESC, u.writer_deadline, a.id"
            " LIMIT 16"
        )
        return await cursor.fetchall()


async def cleanup_locked(
    cursor: Cursor, tenant: UUID, identity: UUID
) -> tuple[dict[str, Any] | None, datetime]:
    await lock_tenant(cursor, tenant)
    await cursor.execute(
        RECEIPT + " WHERE u.tenant_id = %s AND u.artifact_id = %s"
        " AND a.purpose = 'INPUT' AND a.storage_key = %s AND a.object_version IS NULL"
        " AND u.reclaimed_at IS NULL AND " + UNREFERENCED + " FOR UPDATE OF a, u",
        (tenant, identity, identity.hex),
    )
    row = await cursor.fetchone()
    # Recheck references after the row locks as well as when selecting candidates.
    if row is not None:
        await cursor.execute(
            "SELECT 1 FROM moleculeflow.job_inputs"
            " WHERE tenant_id = %s AND artifact_id = %s",
            (tenant, identity),
        )
        if await cursor.fetchone() is not None:
            row = None
    return row, await database_time(cursor)


async def prepare_cleanup(
    pool: Pool, tenant: UUID, identity: UUID
) -> tuple[bool, bool]:
    async with transaction(pool, write=True) as cursor:
        row, now = await cleanup_locked(cursor, tenant, identity)
        if row is None or row["writer_deadline"] > now:
            return False, False
        if row["state"] == "RESERVED":
            marked = await tombstone(cursor, tenant, identity, now)
            return marked, marked and row["reclaim_after"] <= now
        return False, row["state"] == "TOMBSTONED" and row["reclaim_after"] <= now


async def reclaimed(pool: Pool, tenant: UUID, identity: UUID) -> bool:
    async with transaction(pool, write=True) as cursor:
        row, now = await cleanup_locked(cursor, tenant, identity)
        if row is None or row["state"] != "TOMBSTONED" or row["reclaim_after"] > now:
            return False
        await cursor.execute(
            "UPDATE moleculeflow.input_uploads SET reclaimed_at = %s"
            " WHERE artifact_id = %s",
            (now, identity),
        )
        return True
