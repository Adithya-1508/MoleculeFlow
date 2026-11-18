import asyncio
import os
import re
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from psycopg import AsyncConnection, AsyncCursor
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from moleculeflow import migrations
from src.moleculeflow.submission_manifest import (
    JobSubmit,
    canonical_bytes,
    make_manifest,
    normalize,
    parse_json,
)

Pool = AsyncConnectionPool[AsyncConnection[tuple[Any, ...]]]
Cursor = AsyncCursor[dict[str, Any]]
GLOBAL_ADMISSION_LOCK = 0x4D6F6C6541646D31
GLOBAL_JOB_LIMIT = 1000
STORAGE_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
JOB_FIELDS = """
    j.id AS job_id, j.state, j.model_version_id, j.manifest_sha256, j.priority,
    j.max_runtime_seconds, j.created_at, j.updated_at, j.attempt_count,
    j.cleanup_pending, j.failure_code, j.available_at, j.manifest_bytes
"""
UNAVAILABLE = "Required storage is unavailable."


class SubmissionError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class Prepared:
    normalized: dict[str, Any]
    manifest: bytes
    model_max_runtime: int
    artifacts: list[dict[str, Any]]


def response_job(row: dict[str, Any]) -> dict[str, Any]:
    job = dict(row)
    manifest = parse_json(job.pop("manifest_bytes"))
    if "deadline_at" in manifest:
        job["deadline_at"] = manifest["deadline_at"]
    available = job.pop("available_at")
    if job["state"] == "RETRY_WAIT":
        job["next_eligible_at"] = utc_timestamp(available)
    if job["failure_code"] is None:
        del job["failure_code"]
    for name in ("created_at", "updated_at"):
        job[name] = utc_timestamp(job[name])
    for name in ("job_id", "model_version_id"):
        job[name] = str(job[name])
    return job


def utc_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().removesuffix("+00:00") + "Z"


def normalized_request(
    request: JobSubmit, config_schema_id: str, max_runtime: int
) -> dict[str, Any]:
    try:
        return normalize(request, config_schema_id, max_runtime)
    except ValueError as error:
        raise SubmissionError(
            422, "VALIDATION_FAILED", "Invalid model configuration."
        ) from error


async def prepare(
    cursor: Cursor, tenant: UUID, key: str, request: JobSubmit, *, lock_inputs: bool
) -> Prepared | dict[str, Any]:
    await cursor.execute(
        "SELECT active, max_outstanding_jobs FROM moleculeflow.lock_tenant(%s)",
        (tenant,),
    )
    admission = await cursor.fetchone()
    if admission is None or not admission["active"]:
        raise SubmissionError(403, "FORBIDDEN", "Submission is not allowed.")
    await cursor.execute(
        f"""
        SELECT {JOB_FIELDS}, k.request_hash, k.model_max_runtime_seconds
        FROM moleculeflow.submission_keys k
        JOIN moleculeflow.jobs j ON (k.tenant_id, k.job_id) = (j.tenant_id, j.id)
        WHERE k.tenant_id = %s AND k.endpoint_major = 1 AND k.key = %s
        """,
        (tenant, key),
    )
    replay = await cursor.fetchone()
    if replay is not None:
        digest = replay.pop("request_hash")
        max_runtime = replay.pop("model_max_runtime_seconds")
        stored = parse_json(replay["manifest_bytes"])
        if request.model_version_id.lower() != stored["model_version_id"]:
            raise SubmissionError(
                409, "IDEMPOTENCY_CONFLICT", "The key is already in use."
            )
        normalized = normalized_request(
            request, stored["config_schema_id"], max_runtime
        )
        if sha256(canonical_bytes(normalized)).hexdigest() != digest:
            raise SubmissionError(
                409, "IDEMPOTENCY_CONFLICT", "The key is already in use."
            )
        return response_job(replay)

    # The final transaction holds both quota gates before locking model or inputs.
    if lock_inputs:
        await cursor.execute(
            "SELECT pg_advisory_xact_lock(%s)", (GLOBAL_ADMISSION_LOCK,)
        )
        await cursor.execute(
            """
            SELECT count(*) AS total, count(*) FILTER (WHERE tenant_id = %s) AS tenant
            FROM moleculeflow.jobs WHERE terminal_at IS NULL
            """,
            (tenant,),
        )
        counts = await cursor.fetchone()
        assert counts is not None
        if counts["tenant"] >= admission["max_outstanding_jobs"]:
            raise SubmissionError(429, "QUOTA_EXCEEDED", "Tenant job quota reached.")
        if counts["total"] >= GLOBAL_JOB_LIMIT:
            raise SubmissionError(503, "CAPACITY_UNAVAILABLE", "Job admission is full.")

    model_query = (
        "SELECT * FROM moleculeflow.lock_model(%s)"
        if lock_inputs
        else "SELECT * FROM moleculeflow.models WHERE id = %s"
    )
    await cursor.execute(model_query, (UUID(request.model_version_id),))
    model = await cursor.fetchone()
    if model is None or not model["enabled"]:
        raise SubmissionError(404, "NOT_FOUND", "Model version is unavailable.")
    max_runtime = model["max_runtime_seconds"]
    normalized = normalized_request(request, model["config_schema_id"], max_runtime)
    ids = [UUID(item.artifact_id) for item in request.inputs]
    artifact_query = (
        "SELECT * FROM moleculeflow.lock_inputs(%s, %s)"
        if lock_inputs
        else "SELECT * FROM moleculeflow.artifacts"
        " WHERE tenant_id = %s AND id = ANY(%s)"
    )
    await cursor.execute(artifact_query, (tenant, ids))
    found = {row["id"]: row for row in await cursor.fetchall()}
    artifacts = []
    for item, artifact_id in zip(request.inputs, ids, strict=True):
        artifact = found.get(artifact_id)
        if (
            artifact is None
            or artifact["purpose"] != "INPUT"
            or artifact["state"] != "VERIFIED"
        ):
            raise SubmissionError(404, "NOT_FOUND", "Input artifact is unavailable.")
        if (
            artifact["sha256"] != item.sha256
            or artifact["media_type"] not in model["allowed_media_types"]
            or artifact["size_bytes"] > model["max_input_bytes"]
        ):
            raise SubmissionError(422, "VALIDATION_FAILED", "Invalid input artifact.")
        artifacts.append(artifact)
    manifest = make_manifest(
        normalized,
        model["model_sha256"],
        model["adapter_sha256"],
        model["config_schema_id"],
        model["resources"],
    )
    return Prepared(normalized, manifest, max_runtime, artifacts)


def verify_local_inputs(
    root: Path | None, artifacts: list[dict[str, Any]], timeout: int
) -> None:
    directory_flag: int | None = getattr(os, "O_DIRECTORY", None)
    nofollow: int | None = getattr(os, "O_NOFOLLOW", None)
    nonblock: int | None = getattr(os, "O_NONBLOCK", None)
    if root is None or directory_flag is None or nofollow is None or nonblock is None:
        raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
    deadline = monotonic() + timeout
    try:
        directory = os.open(root, os.O_RDONLY | directory_flag)
    except OSError as error:
        raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE) from error
    try:
        for artifact in {item["id"]: item for item in artifacts}.values():
            key = artifact["storage_key"]
            if artifact["object_version"] is not None or not STORAGE_KEY.fullmatch(key):
                raise OSError("invalid local storage identity")
            flags = os.O_RDONLY | nofollow | nonblock
            fd = os.open(key, flags, dir_fd=directory)
            try:
                info = os.fstat(fd)
                size = artifact["size_bytes"]
                if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                    raise OSError("input size or type changed")
                digest = sha256()
                remaining = size
                while remaining > 0:
                    if monotonic() >= deadline:
                        raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
                    chunk = os.read(fd, min(remaining, 131072))
                    if not chunk:
                        raise OSError("input truncated")
                    digest.update(chunk)
                    remaining -= len(chunk)
                if os.read(fd, 1) or digest.hexdigest() != artifact["sha256"]:
                    raise OSError("input checksum changed")
            finally:
                os.close(fd)
    except OSError as error:
        raise SubmissionError(
            503, "INTEGRITY_FAILURE", "Input integrity check failed."
        ) from error
    finally:
        os.close(directory)


async def persist(
    cursor: Cursor, tenant: UUID, key: str, input_data: Prepared
) -> dict[str, Any]:
    await cursor.execute("SELECT current_setting('fsync') AS fsync")
    if await cursor.fetchone() != {"fsync": "on"}:
        raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
    await cursor.execute("SET LOCAL synchronous_commit = 'on'")
    body = input_data.normalized
    manifest_bytes = input_data.manifest
    manifest = parse_json(manifest_bytes)
    job = uuid4()
    await cursor.execute(
        f"""
        INSERT INTO moleculeflow.jobs AS j
            (id, tenant_id, model_version_id, model_sha256, manifest_version,
             manifest_bytes, manifest_sha256, priority, deadline_at,
             max_runtime_seconds, created_at, updated_at)
        VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,%s,
                statement_timestamp(),statement_timestamp())
        RETURNING {JOB_FIELDS}
        """,
        (
            job,
            tenant,
            UUID(body["model_version_id"]),
            manifest["model_sha256"],
            manifest_bytes,
            sha256(manifest_bytes).hexdigest(),
            body["priority"],
            datetime.fromisoformat(body["deadline_at"])
            if "deadline_at" in body
            else None,
            body["max_runtime_seconds"],
        ),
    )
    row = await cursor.fetchone()
    assert row is not None
    await cursor.executemany(
        """
        INSERT INTO moleculeflow.job_inputs
            (job_id, tenant_id, ordinal, artifact_id, sha256)
        VALUES (%s,%s,%s,%s,%s)
        """,
        [
            (job, tenant, i, item["id"], item["sha256"])
            for i, item in enumerate(input_data.artifacts)
        ],
    )
    await cursor.execute(
        """
        INSERT INTO moleculeflow.submission_keys
          (tenant_id, endpoint_major, key, request_hash, job_id,
           model_max_runtime_seconds, expires_at)
        VALUES (%s, 1, %s, %s, %s, %s, %s::timestamptz + interval '24 hours')
        """,
        (
            tenant,
            key,
            sha256(canonical_bytes(body)).hexdigest(),
            job,
            input_data.model_max_runtime,
            row["created_at"],
        ),
    )
    await cursor.execute(
        """
        INSERT INTO moleculeflow.events (id, job_id, event_seq, type, occurred_at)
        VALUES (%s, %s, 1, 'JOB_ACCEPTED', %s)
        """,
        (uuid4(), job, row["created_at"]),
    )
    return response_job(row)


async def admit(
    pool: Pool,
    artifact_root: Path | None,
    verification_slots: asyncio.Semaphore,
    timeout: int,
    tenant: UUID,
    key: str,
    request: JobSubmit,
) -> tuple[bool, dict[str, Any]]:
    prepared: Prepared | None = None
    for final in (False, True):
        async with pool.connection() as conn, conn.transaction():
            await conn.execute(
                "SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE"
            )
            await conn.execute("SET LOCAL search_path = pg_catalog")
            await conn.execute("SET LOCAL lock_timeout = '4s'")
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            lock = await conn.execute(
                "SELECT pg_try_advisory_xact_lock_shared(%s)",
                (migrations.MIGRATION_LOCK,),
            )
            if await lock.fetchone() != (True,):
                raise migrations.MigrationError("migration in progress")
            history = await conn.execute(migrations.READ_LEDGER)
            migrations.validate_history(await history.fetchall())
            async with conn.cursor(row_factory=dict_row) as cursor:
                result = await prepare(cursor, tenant, key, request, lock_inputs=final)
                if isinstance(result, dict):
                    return False, result
                if final:
                    if prepared is None or result.artifacts != prepared.artifacts:
                        raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
                    return True, await persist(cursor, tenant, key, result)
        prepared = result
        await verification_slots.acquire()
        verification = asyncio.create_task(
            asyncio.to_thread(
                verify_local_inputs, artifact_root, result.artifacts, timeout
            )
        )

        def release_slot(task: asyncio.Task[None]) -> None:
            verification_slots.release()
            if not task.cancelled():
                task.exception()

        awaitable = asyncio.shield(verification)
        verification.add_done_callback(release_slot)
        await awaitable
    raise AssertionError("submission did not reach its final transaction")
