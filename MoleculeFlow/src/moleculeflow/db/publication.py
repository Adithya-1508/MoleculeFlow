from uuid import UUID

from src.moleculeflow.db import claims
from src.moleculeflow.db.submission import Pool, SubmissionError
from src.moleculeflow.db.transitions import transaction

ERRORS = {
    **claims.ERRORS,
    "INTEGRITY_FAILURE": (
        422,
        "INTEGRITY_FAILURE",
        "Result manifest failed verification.",
    ),
}


async def _execute(
    pool: Pool, statement: str, arguments: tuple[object, ...]
) -> claims.Row:
    async with transaction(pool, write=True) as cursor:
        await claims.require_worker_connection(cursor)
        await cursor.execute("SET LOCAL synchronous_commit = 'on'")
        await cursor.execute(statement, arguments)
        row = await cursor.fetchone()
    result = row["result"] if row is not None else None
    if isinstance(result, dict):
        return result
    if isinstance(result, str) and result in ERRORS:
        raise SubmissionError(*ERRORS[result])
    from moleculeflow.migrations import MigrationError

    raise MigrationError("invalid response from worker authority")


async def commit_result(
    pool: Pool,
    credential: bytes,
    attempt_id: UUID,
    session_id: UUID,
    epoch: int,
    fence: int,
    manifest_bytes: bytes,
    manifest_sha256: str,
) -> claims.Row:
    return await _execute(
        pool,
        "SELECT moleculeflow.commit_result"
        "(%s,%s,%s,%s::bigint,%s::bigint,%s,%s) AS result",
        (
            credential,
            attempt_id,
            session_id,
            epoch,
            fence,
            manifest_bytes,
            manifest_sha256,
        ),
    )


async def confirm_cleanup(
    pool: Pool,
    credential: bytes,
    session_id: UUID,
    epoch: int,
    slot_id: UUID,
    generation: int,
    attempt_ids: list[UUID],
) -> claims.Row:
    return await _execute(
        pool,
        "SELECT moleculeflow.confirm_cleanup"
        "(%s,%s,%s::bigint,%s,%s::bigint,%s::uuid[]) AS result",
        (credential, session_id, epoch, slot_id, generation, attempt_ids),
    )


async def get_result(pool: Pool, tenant: UUID, job: UUID) -> claims.Row:
    async with transaction(pool) as cursor:
        await cursor.execute(
            "SELECT moleculeflow.get_published_result(%s,%s) AS result",
            (tenant, job),
        )
        row = await cursor.fetchone()
    result = row["result"] if row is not None else None
    if isinstance(result, dict):
        return result
    if result == "FORBIDDEN":
        raise SubmissionError(403, "FORBIDDEN", "Job access is not allowed.")
    if result == "NOT_FOUND":
        raise SubmissionError(404, "NOT_FOUND", "Result is unavailable.")
    from moleculeflow.migrations import MigrationError

    raise MigrationError("invalid response from result authority")
