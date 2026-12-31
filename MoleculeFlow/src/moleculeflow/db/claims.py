from typing import Any, LiteralString
from uuid import UUID

from psycopg.types.json import Jsonb

from moleculeflow.migrations import MigrationError
from src.moleculeflow.db.submission import Cursor, Pool, SubmissionError
from src.moleculeflow.db.transitions import transaction

BIGINT_MAX = 9223372036854775807
Row = dict[str, Any]

ERRORS = {
    "UNAUTHENTICATED": (
        401,
        "UNAUTHENTICATED",
        "Valid bearer credentials are required.",
    ),
    "FORBIDDEN": (403, "FORBIDDEN", "Worker operation is not allowed."),
    "NOT_FOUND": (404, "NOT_FOUND", "Worker object was not found."),
    "VALIDATION_FAILED": (422, "VALIDATION_FAILED", "Invalid worker request."),
    "STALE_LEASE": (409, "STALE_LEASE", "Worker authority is stale."),
    "IDEMPOTENCY_CONFLICT": (
        409,
        "IDEMPOTENCY_CONFLICT",
        "Request identity conflicts.",
    ),
    "SLOT_UNAVAILABLE": (409, "INVALID_STATE", "The worker slot is unavailable."),
    "IDENTITY_EXHAUSTED": (
        409,
        "INVALID_STATE",
        "Worker or job identity is exhausted.",
    ),
    "CAPACITY_UNAVAILABLE": (
        503,
        "CAPACITY_UNAVAILABLE",
        "Claim receipt admission is full.",
    ),
}


async def require_worker_connection(cursor: Cursor) -> None:
    await cursor.execute(
        "SELECT current_user = 'moleculeflow_worker_api' "
        "AND session_user = current_user "
        "AND current_setting('fsync') = 'on' AS authorized"
    )
    if await cursor.fetchone() != {"authorized": True}:
        raise MigrationError(
            "worker database connection or durability configuration is invalid"
        )


async def execute_guard(
    cursor: Cursor, statement: LiteralString, arguments: tuple[object, ...]
) -> Row:
    await require_worker_connection(cursor)
    await cursor.execute("SET LOCAL synchronous_commit = 'on'")
    await cursor.execute(statement, arguments)
    row = await cursor.fetchone()
    result = row["result"] if row is not None else None
    if isinstance(result, dict):
        return result
    if isinstance(result, str) and result in ERRORS:
        raise SubmissionError(*ERRORS[result])
    raise MigrationError("invalid response from worker authority")


async def register(pool: Pool, credential: bytes, profile: Row) -> Row:
    async with transaction(pool, write=True) as cursor:
        return await execute_guard(
            cursor,
            "SELECT moleculeflow.register_worker(%s,%s) AS result",
            (credential, Jsonb(profile)),
        )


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
        return await execute_guard(
            cursor,
            "SELECT moleculeflow.claim_worker(%s,%s,%s::bigint,%s,%s,%s) AS result",
            (credential, session_id, epoch, slot_id, request_id, max_jobs),
        )


async def renew(
    pool: Pool,
    credential: bytes,
    attempt_id: UUID,
    session_id: UUID,
    epoch: int,
    fence: int,
    phase: str,
) -> Row:
    async with transaction(pool, write=True) as cursor:
        return await execute_guard(
            cursor,
            "SELECT moleculeflow.renew_attempt"
            "(%s,%s,%s,%s::bigint,%s::bigint,%s) AS result",
            (credential, attempt_id, session_id, epoch, fence, phase),
        )
