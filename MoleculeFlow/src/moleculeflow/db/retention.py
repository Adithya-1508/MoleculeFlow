from typing import Any, cast

from src.moleculeflow.db.submission import Pool, SubmissionError
from src.moleculeflow.db.transitions import transaction


async def sweep(pool: Pool, retention_seconds: int, batch: int = 500) -> dict[str, Any]:
    """Run one bounded retention sweep; safe to repeat (idempotent)."""
    async with transaction(pool, write=True) as cursor:
        await cursor.execute(
            "SELECT moleculeflow.sweep_retention("
            "make_interval(secs => %s), %s) AS result",
            (retention_seconds, batch),
        )
        row = await cursor.fetchone()
    result = row["result"] if row is not None else None
    if not isinstance(result, dict):
        raise SubmissionError(503, "STORAGE_UNAVAILABLE", "Retention sweep failed.")
    return cast(dict[str, Any], result)
