import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import AsyncConnectionPool, PoolTimeout, TooManyRequests
from pydantic import SecretStr

from moleculeflow import migrations
from moleculeflow.settings import Settings
from src.moleculeflow.api.artifacts import artifact_router
from src.moleculeflow.api.jobs import job_router
from src.moleculeflow.api.lifecycle import lifecycle_router
from src.moleculeflow.api.results import result_router
from src.moleculeflow.api.workers import worker_router
from src.moleculeflow.artifacts import local
from src.moleculeflow.db import artifacts, claims, transitions
from src.moleculeflow.db.submission import Pool

logger = logging.getLogger(__name__)


def artifact_directory_available(path: Path) -> bool:
    return path.is_dir() and os.access(path, os.R_OK | os.W_OK | os.X_OK)


def check_upload_directory(path: Path, input_limit: int) -> None:
    with local.directory(path) as fd:
        local.require_headroom(fd, input_limit)


def database_pool(secret: SecretStr) -> Pool:
    dsn = secret.get_secret_value()
    conninfo_to_dict(dsn)
    return AsyncConnectionPool(
        dsn,
        kwargs={"connect_timeout": 3},
        open=False,
        min_size=0,
        max_size=2,
        max_waiting=4,
        num_workers=1,
        timeout=1,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else Settings.from_env()
    pool: Pool | None = None
    configuration_error = "database configuration missing"
    if config.database_dsn is not None:
        try:
            pool = database_pool(config.database_dsn)
        except (psycopg.ProgrammingError, UnicodeError):
            configuration_error = "database configuration invalid"
    artifact_pool: Pool | None = None
    worker_pool: Pool | None = None
    workers = local.FileWorkers(config.upload_streams + config.download_streams + 1)
    readiness = asyncio.BoundedSemaphore(1)
    if config.artifact_database_dsn is not None:
        try:
            artifact_pool = database_pool(config.artifact_database_dsn)
        except (psycopg.ProgrammingError, UnicodeError):
            logger.info("Artifact database configuration invalid")
    if config.worker_database_dsn is not None:
        try:
            worker_pool = database_pool(config.worker_database_dsn)
        except (psycopg.ProgrammingError, UnicodeError):
            logger.info("Worker database configuration invalid")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            if pool is not None:
                await stack.enter_async_context(pool)
            if artifact_pool is not None:
                await stack.enter_async_context(artifact_pool)
            if worker_pool is not None:
                await stack.enter_async_context(worker_pool)
            await stack.enter_async_context(workers)
            yield

    app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(job_router(config, pool))
    app.include_router(lifecycle_router(config, pool))
    app.include_router(artifact_router(config, artifact_pool, workers))
    app.include_router(worker_router(config, worker_pool))
    app.include_router(result_router(config, worker_pool, pool))

    @app.get("/healthz", operation_id="health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "api_version": "v1"}

    @app.get("/readyz", operation_id="ready", response_model=None)
    async def ready() -> JSONResponse | dict[str, str]:
        try:
            async with asyncio.timeout(2):
                if pool is None:
                    raise migrations.MigrationError(configuration_error)
                if config.artifact_root is not None:
                    lease = await workers.acquire(readiness)
                    try:
                        if artifact_pool is not None:
                            await lease.run(
                                check_upload_directory,
                                config.artifact_root,
                                config.max_input_bytes,
                            )
                        elif not await lease.run(
                            artifact_directory_available, config.artifact_root
                        ):
                            raise migrations.MigrationError(
                                "configured artifact directory unavailable"
                            )
                    finally:
                        lease.close()
                async with pool.connection() as connection, connection.transaction():
                    await connection.execute(
                        "SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY"
                    )
                    await connection.execute("SET LOCAL search_path = pg_catalog")
                    await connection.execute("SET LOCAL lock_timeout = '250ms'")
                    await connection.execute("SET LOCAL statement_timeout = '750ms'")
                    lock = await connection.execute(
                        "SELECT pg_try_advisory_xact_lock_shared(%s)",
                        (migrations.MIGRATION_LOCK,),
                    )
                    if await lock.fetchone() != (True,):
                        raise migrations.MigrationError("migration in progress")
                    await migrations.validate_current(connection)
                if config.artifact_database_dsn is not None:
                    if artifact_pool is None or config.artifact_root is None:
                        raise migrations.MigrationError(
                            "artifact configuration invalid"
                        )
                    async with artifacts.transaction(artifact_pool) as cursor:
                        await artifacts.check_policy(cursor, config)
                if config.worker_database_dsn is not None:
                    if worker_pool is None:
                        raise migrations.MigrationError("worker configuration invalid")
                    async with transitions.transaction(worker_pool) as cursor:
                        await claims.require_worker_connection(cursor)
        except migrations.MigrationError as error:
            logger.info("Readiness rejected: %s", error)
        except (OSError, PoolTimeout, TooManyRequests, psycopg.Error) as error:
            logger.info("Readiness dependency check failed: %s", type(error).__name__)
        else:
            return await health()
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "1"},
            content={
                "code": "STORAGE_UNAVAILABLE",
                "message": "Required storage is unavailable.",
                "request_id": str(uuid4()),
                "retryable": True,
                "details": [],
            },
        )

    return app
