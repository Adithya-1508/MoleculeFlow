from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from psycopg import sql
from psycopg.rows import dict_row

from moleculeflow import migrations
from src.moleculeflow.db.submission import (
    JOB_STATE_FIELDS,
    Cursor,
    Pool,
    SubmissionError,
    response_job,
)

# Preserve the exact submitted deadline, including precision beyond timestamptz.
QUERY_FIELDS = sql.SQL(
    JOB_STATE_FIELDS
    + """
    , CASE WHEN j.deadline_at IS NOT NULL THEN j.manifest_bytes END AS manifest_bytes
"""
)
Anchor = tuple[datetime, UUID]


@asynccontextmanager
async def transaction(pool: Pool, *, write: bool = False) -> AsyncIterator[Cursor]:
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            "SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE"
            if write
            else "SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY"
        )
        await conn.execute("SET LOCAL search_path = pg_catalog")
        await conn.execute("SET LOCAL lock_timeout = '4s'")
        await conn.execute("SET LOCAL statement_timeout = '5s'")
        lock = await conn.execute(
            "SELECT pg_try_advisory_xact_lock_shared(%s)", (migrations.MIGRATION_LOCK,)
        )
        if await lock.fetchone() != (True,):
            raise migrations.MigrationError("migration in progress")
        await migrations.validate_current(conn)
        async with conn.cursor(row_factory=dict_row) as cursor:
            yield cursor


def forbidden() -> SubmissionError:
    return SubmissionError(403, "FORBIDDEN", "Job access is not allowed.")


def not_found() -> SubmissionError:
    return SubmissionError(404, "NOT_FOUND", "Job is unavailable.")


async def require_active(cursor: Cursor, tenant: UUID) -> None:
    await cursor.execute(
        "SELECT id FROM moleculeflow.tenants WHERE id = %s AND active", (tenant,)
    )
    if await cursor.fetchone() is None:
        raise forbidden()


async def get_job(
    pool: Pool, tenant: UUID, job: UUID, *, cancel: bool = False
) -> dict[str, Any]:
    async with transaction(pool, write=cancel) as cursor:
        if cancel:
            await cursor.execute("SET LOCAL synchronous_commit = 'on'")
            await cursor.execute(
                "SELECT moleculeflow.cancel_queued_job(%s, %s) AS outcome",
                (tenant, job),
            )
            outcome = (await cursor.fetchone() or {}).get("outcome")
            if outcome == "FORBIDDEN":
                raise forbidden()
            if outcome == "NOT_FOUND":
                raise not_found()
            if outcome == "CONFLICT":
                raise SubmissionError(
                    409, "JOB_STATE_CONFLICT", "Job cannot be cancelled."
                )
            if outcome != "CANCELLED":
                raise migrations.MigrationError("unexpected cancellation outcome")
        else:
            await require_active(cursor, tenant)
        await cursor.execute(
            sql.SQL("""
                SELECT {} FROM moleculeflow.jobs j WHERE j.tenant_id = %s AND j.id = %s
            """).format(QUERY_FIELDS),
            (tenant, job),
        )
        row = await cursor.fetchone()
        if row is None:
            raise not_found()
        return response_job(row)


async def job_page(
    pool: Pool, tenant: UUID, state: str | None, after: Anchor | None, limit: int
) -> tuple[list[dict[str, Any]], Anchor | None]:
    params: list[UUID | datetime | str | int] = [tenant]
    filters: sql.Composable = sql.SQL("")
    if state is not None:
        filters += sql.SQL(" AND j.state = %s")
        params.append(state)
    if after is not None:
        filters += sql.SQL(" AND (j.created_at, j.id) < (%s, %s)")
        params.extend(after)
    params.append(limit + 1)
    async with transaction(pool) as cursor:
        await require_active(cursor, tenant)
        await cursor.execute(
            sql.SQL("""
                SELECT {} FROM moleculeflow.jobs j WHERE j.tenant_id = %s{}
                ORDER BY j.created_at DESC, j.id DESC LIMIT %s
            """).format(QUERY_FIELDS, filters),
            params,
        )
        rows = await cursor.fetchall()
    page = rows[:limit]
    next_anchor = None
    if len(rows) > limit:
        next_anchor = (
            cast(datetime, page[-1]["created_at"]),
            cast(UUID, page[-1]["job_id"]),
        )
    return [response_job(row) for row in page], next_anchor


async def enabled_models(pool: Pool, tenant: UUID) -> list[dict[str, Any]]:
    async with transaction(pool) as cursor:
        await require_active(cursor, tenant)
        await cursor.execute("""
            SELECT id::text AS model_version_id, model_sha256, adapter_sha256,
                config_schema_id, resources, max_runtime_seconds, 'ENABLED' AS status,
                manifest -> 'name' AS name, manifest -> 'version' AS version,
                manifest -> 'license_id' AS license_id,
                manifest -> 'supports_batch' AS supports_batch,
                manifest -> 'max_batch_size' AS max_batch_size
            FROM moleculeflow.models WHERE enabled ORDER BY model_id COLLATE "C", id
        """)
        return await cursor.fetchall()
