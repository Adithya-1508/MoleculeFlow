import asyncio
import logging
from pathlib import Path

from moleculeflow.api import database_pool
from moleculeflow.settings import Settings
from src.moleculeflow.api.artifacts import DEPENDENCY_ERRORS
from src.moleculeflow.artifacts import local
from src.moleculeflow.db import artifacts, retention
from src.moleculeflow.db.submission import Pool, SubmissionError


async def reconcile(pool: Pool, root: Path) -> tuple[int, int]:
    tombstoned = reclaimed = 0
    async with local.FileWorkers(1) as workers:
        slot = asyncio.BoundedSemaphore(1)
        for candidate in await artifacts.cleanup_candidates(pool):
            tenant, identity = candidate["tenant_id"], candidate["id"]
            try:
                marked, eligible = await artifacts.prepare_cleanup(
                    pool, tenant, identity
                )
            except Exception as error:
                # Fail fast (drift and I/O faults fence the run), but name the
                # candidate so a poison row is findable from logs alone.
                logging.getLogger(__name__).warning(
                    "Cleanup preparation failed for %s: %s",
                    identity,
                    type(error).__name__,
                )
                raise
            tombstoned += marked
            if not eligible:
                continue
            lease = await workers.acquire(slot)
            try:
                await lease.run(local.discard_input, root, identity.hex)
            except BlockingIOError:
                continue
            except Exception as error:
                logging.getLogger(__name__).warning(
                    "Cleanup discard failed for %s: %s",
                    identity,
                    type(error).__name__,
                )
                raise
            else:
                try:
                    reclaimed += await artifacts.reclaimed(pool, tenant, identity)
                except Exception as error:
                    logging.getLogger(__name__).warning(
                        "Cleanup reclaim record failed for %s: %s",
                        identity,
                        type(error).__name__,
                    )
                    raise
            finally:
                lease.close()
                await workers.drained.wait()
    return tombstoned, reclaimed


async def main() -> int:
    config = Settings.from_env()
    if config.reconciler_database_dsn is None or config.artifact_root is None:
        print("Configure the reconciler database and Linux-local storage root.")
        return 1
    try:
        async with database_pool(config.reconciler_database_dsn) as pool:
            async with asyncio.timeout(config.artifact_timeout_seconds):
                tombstoned, reclaimed = await reconcile(pool, config.artifact_root)
            swept = await retention.sweep(pool, config.receipt_retention_seconds)
    except (*DEPENDENCY_ERRORS, SubmissionError) as error:
        print(f"Artifact reconciliation unavailable ({type(error).__name__}).")
        return 1
    print(f"Artifact reservations tombstoned={tombstoned} reclaimed={reclaimed}")
    print(
        "Retention receipts_swept={receipts_swept} "
        "tombstones_swept={tombstones_swept} "
        "sessions_swept={sessions_swept}".format(**swept)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
