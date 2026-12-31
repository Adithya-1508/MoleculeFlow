import asyncio
import logging
from collections.abc import Awaitable, Callable
from hashlib import sha256
from typing import Any, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout, TooManyRequests
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.requests import ClientDisconnect

from moleculeflow.migrations import MigrationError
from moleculeflow.settings import Settings
from src.moleculeflow.api.jobs import (
    TOKEN,
    authenticate,
    error_response,
    load_json,
    load_tenant_tokens,
)
from src.moleculeflow.db import claims, publication
from src.moleculeflow.db.submission import UNAVAILABLE, Pool, SubmissionError
from src.moleculeflow.submission_manifest import Digest, ModelUUID, canonical_bytes

logger = logging.getLogger(__name__)
Decimal = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")


class OutputRef(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
    artifact_id: ModelUUID
    sha256: Digest
    media_type: str = Field(min_length=1, max_length=128)

    @field_validator("artifact_id")
    @classmethod
    def normalize(cls, value: str) -> str:
        return str(UUID(value))


class Validation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    validator_version: str = Field(min_length=1)
    passed: Literal[True]
    summary: str = Field(max_length=2048)


class Provenance(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    runtime_sha256: Digest
    model_sha256: Digest
    source_revision: str = Field(min_length=1)
    device_description: str = Field(min_length=1)
    framework_version: str = Field(min_length=1)
    driver_version: str = Field(min_length=1)
    precision: str
    deterministic_requested: bool
    determinism_limitations: list[str]
    dependency_digests: dict[str, Digest]


class ResultManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    job_id: ModelUUID
    attempt_id: ModelUUID
    execution_manifest_sha256: Digest
    outputs: list[OutputRef] = Field(min_length=1, max_length=32)
    validation: Validation
    provenance: Provenance

    @field_validator("job_id", "attempt_id")
    @classmethod
    def normalize(cls, value: str) -> str:
        return str(UUID(value))


class ResultCommit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    worker_session_id: ModelUUID
    worker_epoch: str = Decimal
    fence: str = Decimal
    manifest_sha256: Digest
    manifest: ResultManifest

    @field_validator("worker_session_id")
    @classmethod
    def normalize(cls, value: str) -> str:
        return str(UUID(value))

    @field_validator("worker_epoch", "fence")
    @classmethod
    def bounded(cls, value: str) -> str:
        if int(value) > claims.BIGINT_MAX:
            raise ValueError("value exceeds the database bound")
        return value


class Cleanup(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    worker_session_id: ModelUUID
    worker_epoch: str = Decimal
    slot_id: ModelUUID
    occupant_generation: str = Decimal
    attempt_ids: list[ModelUUID] = Field(min_length=1, max_length=8)
    # Contract fields. The recorded attestation scope is process-group
    # emptiness only; no device state is claimed for the CPU mock profile.
    process_exit_verified: Literal[True]
    device_cleanup_verified: Literal[True]

    @field_validator("worker_session_id", "slot_id")
    @classmethod
    def normalize(cls, value: str) -> str:
        return str(UUID(value))

    @field_validator("attempt_ids")
    @classmethod
    def normalize_attempts(cls, values: list[str]) -> list[str]:
        normalized = [str(UUID(value)) for value in values]
        if len(set(normalized)) != len(normalized):
            raise ValueError("attempt ids must be distinct")
        return normalized

    @field_validator("worker_epoch", "occupant_generation")
    @classmethod
    def bounded(cls, value: str) -> str:
        if int(value) > claims.BIGINT_MAX:
            raise ValueError("value exceeds the database bound")
        return value


def result_router(
    config: Settings, worker_pool: Pool | None, tenant_pool: Pool | None
) -> APIRouter:
    router = APIRouter()
    tenant_credentials = load_tenant_tokens(config.tenant_tokens)

    async def respond_worker(
        request: Request,
        operation: Callable[[Pool, bytes, Any], Awaitable[claims.Row]],
    ) -> JSONResponse:
        try:
            values = request.headers.getlist("authorization")
            scheme, _, token = (
                values[0].partition(" ") if len(values) == 1 else ("", "", "")
            )
            if scheme.lower() != "bearer" or TOKEN.fullmatch(token) is None:
                raise SubmissionError(
                    401, "UNAUTHENTICATED", "Valid bearer credentials are required."
                )
            digest = sha256(token.encode("ascii")).digest()
            if digest in tenant_credentials:
                raise SubmissionError(
                    401, "UNAUTHENTICATED", "Valid bearer credentials are required."
                )
            if worker_pool is None:
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            async with asyncio.timeout(config.operation_timeout_seconds):
                return JSONResponse(
                    content=await operation(
                        worker_pool, digest, await load_json(request)
                    )
                )
        except SubmissionError as error:
            return error_response(error)
        except ValidationError:
            return error_response(
                SubmissionError(422, "VALIDATION_FAILED", "Invalid worker request.")
            )
        except ClientDisconnect:
            return error_response(
                SubmissionError(400, "INVALID_REQUEST", "Incomplete request.")
            )
        except (
            MigrationError,
            psycopg.Error,
            PoolTimeout,
            TooManyRequests,
            TimeoutError,
        ) as error:
            logger.info("Result operation unavailable: %s", type(error).__name__)
            return error_response(
                SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            )

    @router.post(
        "/internal/v1/attempts/{attempt_id}/commit", operation_id="commitResult"
    )
    async def commit(request: Request, attempt_id: UUID) -> JSONResponse:
        async def operation(pool: Pool, credential: bytes, data: Any) -> claims.Row:
            body = ResultCommit.model_validate(data)
            manifest = body.manifest.model_dump()
            contents = canonical_bytes(manifest)
            if sha256(contents).hexdigest() != body.manifest_sha256:
                raise SubmissionError(
                    422,
                    "INTEGRITY_FAILURE",
                    "Result manifest digest does not match its canonical bytes.",
                )
            return await publication.commit_result(
                pool,
                credential,
                attempt_id,
                UUID(body.worker_session_id),
                int(body.worker_epoch),
                int(body.fence),
                contents,
                body.manifest_sha256,
            )

        return await respond_worker(request, operation)

    @router.post("/internal/v1/slots/cleanup", operation_id="confirmCleanup")
    async def cleanup(request: Request) -> JSONResponse:
        async def operation(pool: Pool, credential: bytes, data: Any) -> claims.Row:
            body = Cleanup.model_validate(data)
            return await publication.confirm_cleanup(
                pool,
                credential,
                UUID(body.worker_session_id),
                int(body.worker_epoch),
                UUID(body.slot_id),
                int(body.occupant_generation),
                [UUID(value) for value in body.attempt_ids],
            )

        return await respond_worker(request, operation)

    @router.get("/v1/jobs/{job_id}/result", operation_id="getResult")
    async def get_result(request: Request, job_id: UUID) -> JSONResponse:
        try:
            tenant = authenticate(request, tenant_credentials)
            if tenant_pool is None:
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            async with asyncio.timeout(config.operation_timeout_seconds):
                return JSONResponse(
                    content=await publication.get_result(tenant_pool, tenant, job_id)
                )
        except SubmissionError as error:
            return error_response(error)
        except (
            MigrationError,
            psycopg.Error,
            PoolTimeout,
            TooManyRequests,
            TimeoutError,
        ) as error:
            logger.info("Result read unavailable: %s", type(error).__name__)
            return error_response(
                SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            )

    return router
