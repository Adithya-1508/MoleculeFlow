import asyncio
import logging
import re
from collections.abc import AsyncIterator
from contextlib import suppress
from hashlib import sha256
from uuid import UUID

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from psycopg_pool import PoolTimeout, TooManyRequests
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from moleculeflow import migrations
from moleculeflow.settings import Settings
from src.moleculeflow.api.jobs import (
    KEY,
    authenticate,
    error_response,
    load_tenant_tokens,
)
from src.moleculeflow.artifacts import local
from src.moleculeflow.db import artifacts
from src.moleculeflow.db.submission import UNAVAILABLE, Pool, SubmissionError

logger = logging.getLogger(__name__)
MEDIA = re.compile(
    r"[!#$%&'*+.^_`|~0-9a-z-]+/[!#$%&'*+.^_`|~0-9a-z-]+", re.ASCII | re.I
)
DIGEST = re.compile(r"[a-f0-9]{64}", re.ASCII)
DEPENDENCY_ERRORS = (
    migrations.MigrationError,
    psycopg.Error,
    PoolTimeout,
    TooManyRequests,
    OSError,
)


def media_type(request: Request, name: str) -> str:
    values = request.headers.getlist(name)
    if len(values) != 1:
        raise SubmissionError(
            415, "UNSUPPORTED_MEDIA_TYPE", f"Supply one {name} header."
        )
    media = values[0].strip(" \t")
    if len(media) > 128 or MEDIA.fullmatch(media) is None:
        raise SubmissionError(415, "UNSUPPORTED_MEDIA_TYPE", "Invalid media type.")
    return media.lower()


async def receive_input(
    request: Request,
    maximum: int,
    expected: str | None,
    chunk_size: int,
    deadline: float,
    lease: local.FileLease,
    fd: int | None = None,
) -> tuple[int, str]:
    digest = sha256()
    prefix = bytearray()
    size = 0
    clock = asyncio.get_running_loop().time
    async for chunk in request.stream():
        if len(chunk) > maximum - size:
            raise SubmissionError(
                413, "BODY_TOO_LARGE", "Input exceeds the byte limit."
            )
        size += len(chunk)
        view = memoryview(chunk)
        for offset in range(0, len(view), chunk_size):
            if clock() >= deadline:
                raise TimeoutError
            data = view[offset : offset + chunk_size]
            digest.update(data)
            if fd is not None:
                needed = local.PREFIX_SIZE - len(prefix)
                if needed:
                    prefix.extend(data[:needed])
                    if local.is_archive(prefix):
                        raise SubmissionError(
                            422, "VALIDATION_FAILED", "Archive input is unsupported."
                        )
                await lease.run(local.write_all, fd, data, deadline)
    if clock() >= deadline:
        raise TimeoutError
    actual = digest.hexdigest()
    if expected is not None and expected != actual:
        raise SubmissionError(
            422, "VALIDATION_FAILED", "Artifact checksum does not match."
        )
    return size, actual


async def publish_input(
    request: Request,
    lease: local.FileLease,
    root_fd: int,
    fd: int,
    key: str,
    deadline: float,
) -> None:
    write = asyncio.create_task(lease.run(local.publish, root_fd, fd, key, deadline))
    disconnected = asyncio.ensure_future(request.receive())
    try:
        done, _ = await asyncio.wait(
            (write, disconnected), return_when=asyncio.FIRST_COMPLETED
        )
        if disconnected in done:
            disconnected.result()
            raise ClientDisconnect
        write.result()
    finally:
        disconnected.cancel()
        write.cancel()
        await asyncio.gather(disconnected, write, return_exceptions=True)


class InputDownload(StreamingResponse):
    def __init__(
        self,
        fd: int,
        size: int,
        digest: str,
        deadline: float,
        chunk_size: int,
        lease: local.FileLease,
    ) -> None:
        self.fd = fd
        self.deadline = deadline
        self.lease = lease
        super().__init__(
            self.content(size, chunk_size),
            media_type=artifacts.MEDIA_TYPE,
            headers={"Content-Length": str(size), "X-Content-SHA256": digest},
        )

    async def content(self, size: int, chunk_size: int) -> AsyncIterator[bytes]:
        remaining = size
        while remaining:
            chunk = await self.lease.run(
                local.read_input, self.fd, min(chunk_size, remaining)
            )
            if not chunk:
                raise OSError("artifact truncated during transfer")
            remaining -= len(chunk)
            yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            if asyncio.get_running_loop().time() >= self.deadline:
                await error_response(
                    SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
                )(scope, receive, send)
                return
            async with asyncio.timeout_at(self.deadline):
                await super().__call__(scope, receive, send)
        finally:
            self.lease.close()


def artifact_router(
    config: Settings, pool: Pool | None, workers: local.FileWorkers
) -> APIRouter:
    router = APIRouter()
    tokens = load_tenant_tokens(config.tenant_tokens)
    uploads = asyncio.BoundedSemaphore(config.upload_streams)
    downloads = asyncio.BoundedSemaphore(config.download_streams)
    root = config.artifact_root

    @router.post("/v1/artifacts", operation_id="uploadInput", response_model=None)
    async def upload(request: Request) -> JSONResponse:
        lease: local.FileLease | None = None
        prewrite: artifacts.Reservation | None = None

        async def acquire() -> None:
            nonlocal lease
            lease = await workers.acquire(uploads)

        async def abandon() -> None:
            assert pool is not None and prewrite is not None
            await artifacts.abandon(pool, tenant, prewrite)

        try:
            tenant = authenticate(request, tokens)
            keys = request.headers.getlist("idempotency-key")
            if len(keys) != 1 or KEY.fullmatch(keys[0]) is None:
                raise SubmissionError(
                    400, "INVALID_REQUEST", "A valid Idempotency-Key is required."
                )
            if media_type(request, "Content-Type") != artifacts.MEDIA_TYPE:
                raise SubmissionError(
                    415, "UNSUPPORTED_MEDIA_TYPE", "Use application/octet-stream."
                )
            media = media_type(request, "X-Artifact-Media-Type")
            hashes = request.headers.getlist("x-content-sha256")
            if len(hashes) > 1 or (hashes and DIGEST.fullmatch(hashes[0]) is None):
                raise SubmissionError(
                    400, "INVALID_REQUEST", "Invalid checksum header."
                )
            if pool is None or root is None:
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            expected = hashes[0] if hashes else None
            deadline = (
                asyncio.get_running_loop().time() + config.artifact_timeout_seconds
            )
            async with asyncio.timeout_at(deadline):
                receipt = await artifacts.reserve(
                    pool, config, tenant, keys[0], media, acquire
                )
                assert lease is not None
                if isinstance(receipt, dict):
                    size, digest = await receive_input(
                        request,
                        max(config.max_input_bytes, receipt["size_bytes"]),
                        expected,
                        config.artifact_chunk_bytes,
                        deadline,
                        lease,
                    )
                    if (size, digest, media) != (
                        receipt["size_bytes"],
                        receipt["sha256"],
                        receipt["media_type"],
                    ):
                        raise SubmissionError(
                            409,
                            "IDEMPOTENCY_CONFLICT",
                            "Upload key already has a different identity.",
                        )
                    return JSONResponse(
                        status_code=200, content=artifacts.response(receipt)
                    )
                prewrite = receipt
                try:
                    directory = await lease.run(lease.open_writer, root)
                    pending_bytes = await artifacts.check_writer(
                        pool, tenant, receipt.identity
                    )
                    await lease.run(local.require_headroom, directory, pending_bytes)
                except OSError:
                    with suppress(*DEPENDENCY_ERRORS):
                        await abandon()
                        prewrite = None
                    raise
                await artifacts.begin_staging(pool, tenant, receipt)
                prewrite = None
                fd = await lease.run(lease.open_stage, directory, receipt.identity.hex)
                size, digest = await receive_input(
                    request,
                    config.max_input_bytes,
                    expected,
                    config.artifact_chunk_bytes,
                    deadline,
                    lease,
                    fd,
                )
                await publish_input(
                    request, lease, directory, fd, receipt.identity.hex, deadline
                )
                if asyncio.get_running_loop().time() >= deadline:
                    raise TimeoutError
                metadata = await artifacts.finalize(pool, tenant, receipt, size, digest)
                return JSONResponse(status_code=201, content=metadata)
        except SubmissionError as error:
            result = error_response(error)
        except ClientDisconnect:
            result = error_response(
                SubmissionError(400, "INVALID_REQUEST", "Incomplete request.")
            )
        except DEPENDENCY_ERRORS as error:
            logger.info("Artifact upload unavailable: %s", type(error).__name__)
            result = error_response(
                SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            )
        finally:
            if lease is not None:
                lease.close(abandon if prewrite is not None else None)
        if request.scope.get("http_version", "1.1").startswith("1."):
            result.headers["Connection"] = "close"
        return result

    @router.get(
        "/v1/artifacts/{artifact_id}/content",
        operation_id="downloadArtifact",
        response_model=None,
    )
    async def download(
        artifact_id: str, request: Request
    ) -> JSONResponse | InputDownload:
        lease: local.FileLease | None = None
        try:
            tenant = authenticate(request, tokens)
            try:
                identity = UUID(artifact_id)
            except ValueError as error:
                raise SubmissionError(
                    404, "NOT_FOUND", "Artifact is unavailable."
                ) from error
            if pool is None or root is None:
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            deadline = (
                asyncio.get_running_loop().time() + config.artifact_timeout_seconds
            )
            async with asyncio.timeout_at(deadline):
                row = await artifacts.verified(pool, tenant, identity)
                lease = await workers.acquire(downloads)
                try:
                    if row["object_version"] is not None:
                        raise OSError("unexpected object version")
                    fd = await lease.run(lease.open_input, root, row["storage_key"])
                    await lease.run(
                        local.verify,
                        fd,
                        row["size_bytes"],
                        row["sha256"],
                        config.artifact_chunk_bytes,
                        deadline,
                    )
                except TimeoutError:
                    raise
                except OSError as error:
                    logger.warning(
                        "Artifact integrity incident for %s: %s",
                        identity,
                        type(error).__name__,
                    )
                    raise SubmissionError(
                        503, "INTEGRITY_FAILURE", "Artifact integrity check failed."
                    ) from error
            response = InputDownload(
                fd,
                row["size_bytes"],
                row["sha256"],
                deadline,
                config.artifact_chunk_bytes,
                lease,
            )
            lease = None
            return response
        except SubmissionError as error:
            return error_response(error)
        except DEPENDENCY_ERRORS as error:
            logger.info("Artifact download unavailable: %s", type(error).__name__)
            return error_response(
                SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            )
        finally:
            if lease is not None:
                lease.close()

    return router
