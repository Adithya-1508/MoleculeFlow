from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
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
    SELECT a.*, u.writer_deadline, u.superseded_at, u.reclaim_after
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
        if write:
            await migrations.validate_current(conn)
            fsync = await conn.execute("SHOW fsync")
            if await fsync.fetchone() != ("on",):
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            await conn.execute("SET LOCAL synchronous_commit = 'on'")
            await conn.execute(
                "SELECT pg_advisory_xact_lock(%s)", (GLOBAL_ARTIFACT_LOCK,)
            )
        else:
            history = await conn.execute(migrations.READ_LEDGER)
            migrations.validate_history(await history.fetchall())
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


async def database_time(cursor: Cursor) -> datetime:
    await cursor.execute("SELECT clock_timestamp() AS now")
    return cast(datetime, (await cursor.fetchone() or {})["now"])


@dataclass(frozen=True)
class Reservation:
    identity: UUID
    writer: UUID


def admission_policy(config: Settings) -> list[int]:
    return [
        config.max_input_bytes,
        config.tenant_artifact_bytes,
        config.tenant_upload_reservations,
        config.global_upload_reservations,
        config.global_artifact_bytes,
        config.artifact_timeout_seconds,
        config.artifact_cleanup_grace_seconds,
    ]


async def check_policy(cursor: Cursor, config: Settings) -> None:
    await cursor.execute("SELECT limits FROM moleculeflow.input_admission_policy")
    row = await cursor.fetchone()
    if row is not None and row["limits"] != admission_policy(config):
        raise migrations.MigrationError("artifact admission policy mismatch")


async def reserve(
    pool: Pool,
    config: Settings,
    tenant: UUID,
    key: str,
    media: str,
    acquire_stream: Callable[[], Awaitable[None]],
) -> Reservation | dict[str, Any]:
    async with transaction(pool, write=True) as cursor:
        await cursor.execute(
            "SELECT active FROM moleculeflow.tenants WHERE id = %s", (tenant,)
        )
        owner = await cursor.fetchone()
        if owner is None or not owner["active"]:
            raise SubmissionError(403, "FORBIDDEN", "Artifact upload is not allowed.")
        await cursor.execute(
            RECEIPT + " WHERE u.tenant_id = %s AND u.endpoint_major = 1"
            " AND u.key = %s AND u.superseded_at IS NULL",
            (tenant, key),
        )
        receipt = await cursor.fetchone()
        if receipt is not None and receipt["state"] == "VERIFIED":
            await acquire_stream()
            return receipt
        reservation = Reservation(uuid4(), uuid4())
        await cursor.execute(
            "SELECT moleculeflow.reserve_input(%s,%s,%s,%s,%s::bigint[],%s) AS status",
            (
                tenant,
                reservation.identity,
                reservation.writer,
                key,
                admission_policy(config),
                media,
            ),
        )
        result = await cursor.fetchone()
        assert result is not None
        status = result["status"]
        if status == 415:
            raise SubmissionError(
                415, "UNSUPPORTED_MEDIA_TYPE", "Unsupported artifact type."
            )
        if status == 429:
            raise SubmissionError(
                429, "QUOTA_EXCEEDED", "Artifact tenant limit reached."
            )
        if status == 503:
            raise SubmissionError(503, "OVERLOADED", "Artifact admission is busy.")
        if status == 409:
            raise SubmissionError(409, "CONFLICT", "Upload key is unavailable.")
        if status == 403:
            raise SubmissionError(403, "FORBIDDEN", "Artifact upload is not allowed.")
        assert status == 201
        await acquire_stream()
        return reservation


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
            WHERE u.reclaimed_at IS NULL AND u.abandoned_at IS NULL
                AND a.state IN ('RESERVED', 'TOMBSTONED')
            """
        )
        pending = await cursor.fetchone()
        assert pending is not None
        return int(pending["pending_bytes"])


async def transition(
    cursor: Cursor,
    tenant: UUID,
    artifact_id: UUID,
    action: str,
    writer: UUID | None = None,
    size: int | None = None,
    digest: str | None = None,
) -> bool:
    await cursor.execute(
        "SELECT moleculeflow.transition_input(%s, %s, %s, %s, %s, %s) AS changed",
        (tenant, artifact_id, action, writer, size, digest),
    )
    return (await cursor.fetchone()) == {"changed": True}


async def abandon(pool: Pool, tenant: UUID, reservation: Reservation) -> None:
    async with transaction(pool, write=True) as cursor:
        await transition(
            cursor, tenant, reservation.identity, "abandon", reservation.writer
        )


async def begin_staging(pool: Pool, tenant: UUID, reservation: Reservation) -> None:
    async with transaction(pool, write=True) as cursor:
        if not await transition(
            cursor, tenant, reservation.identity, "stage", reservation.writer
        ):
            raise expired()


async def finalize(
    pool: Pool, tenant: UUID, reservation: Reservation, size: int, digest: str
) -> dict[str, Any]:
    async with transaction(pool, write=True) as cursor:
        if not await transition(
            cursor,
            tenant,
            reservation.identity,
            "finalize",
            reservation.writer,
            size,
            digest,
        ):
            raise expired()
        await cursor.execute(
            "SELECT * FROM moleculeflow.artifacts WHERE tenant_id = %s AND id = %s",
            (tenant, reservation.identity),
        )
        row = await cursor.fetchone()
        assert row is not None
        return response(row)


async def verified(pool: Pool, tenant: UUID, artifact_id: UUID) -> dict[str, Any]:
    # Authorization lives in the SECURITY DEFINER function: owned verified
    # inputs and published outputs of the tenant's own results only.
    async with transaction(pool) as cursor:
        await cursor.execute(
            "SELECT moleculeflow.tenant_downloadable_artifact(%s, %s) AS artifact",
            (tenant, artifact_id),
        )
        row = await cursor.fetchone()
        if row is None or row["artifact"] is None:
            raise SubmissionError(404, "NOT_FOUND", "Artifact is unavailable.")
        return cast(dict[str, Any], row["artifact"])


async def cleanup_candidates(pool: Pool) -> list[dict[str, Any]]:
    async with transaction(pool) as cursor:
        await cursor.execute(
            "SELECT a.tenant_id, a.id FROM moleculeflow.input_uploads u"
            " JOIN moleculeflow.artifacts a ON a.id = u.artifact_id"
            " WHERE u.reclaimed_at IS NULL AND u.abandoned_at IS NULL"
            " AND a.purpose = 'INPUT'"
            " AND ((a.state = 'RESERVED'"
            " AND u.writer_deadline <= statement_timestamp())"
            " OR (a.state = 'TOMBSTONED' AND u.reclaim_after <= statement_timestamp()))"
            " AND "
            + UNREFERENCED
            + " ORDER BY (a.state = 'TOMBSTONED') DESC, u.writer_deadline, a.id"
            " LIMIT 16"
        )
        return await cursor.fetchall()


async def prepare_cleanup(
    pool: Pool, tenant: UUID, identity: UUID
) -> tuple[bool, bool]:
    async with transaction(pool, write=True) as cursor:
        marked = await cleanup_transition(cursor, tenant, identity, "expire")
        await cursor.execute(
            "SELECT 1 FROM moleculeflow.input_uploads u"
            " JOIN moleculeflow.artifacts a"
            " ON (a.tenant_id, a.id) = (u.tenant_id, u.artifact_id)"
            " WHERE u.tenant_id = %s AND u.artifact_id = %s"
            " AND a.purpose = 'INPUT' AND a.storage_key = %s"
            " AND a.object_version IS NULL"
            " AND a.state = 'TOMBSTONED' AND u.tombstoned_at IS NOT NULL"
            " AND u.reclaimed_at IS NULL AND u.abandoned_at IS NULL"
            " AND u.reclaim_after <= clock_timestamp() AND " + UNREFERENCED,
            (tenant, identity, identity.hex),
        )
        return marked, await cursor.fetchone() is not None


async def reclaimed(pool: Pool, tenant: UUID, identity: UUID) -> bool:
    async with transaction(pool, write=True) as cursor:
        return await cleanup_transition(cursor, tenant, identity, "reclaim")


async def cleanup_transition(
    cursor: Cursor, tenant: UUID, identity: UUID, action: str
) -> bool:
    await cursor.execute(
        "SELECT moleculeflow.reconcile_input(%s, %s, %s) AS changed",
        (tenant, identity, action),
    )
    return (await cursor.fetchone()) == {"changed": True}
