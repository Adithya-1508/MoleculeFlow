import asyncio
import logging
from collections.abc import Awaitable, Callable
from hashlib import sha256
from typing import Literal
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
    error_response,
    load_json,
    load_tenant_tokens,
)
from src.moleculeflow.db import claims
from src.moleculeflow.db.submission import UNAVAILABLE, Pool, SubmissionError
from src.moleculeflow.submission_manifest import (
    Digest,
    JsonInteger,
    ModelUUID,
    Resources,
    integral_number,
)

logger = logging.getLogger(__name__)


class ReportedResources(Resources):
    @field_validator("*", mode="before")
    @classmethod
    def integers(cls, value: object) -> object:
        return integral_number(value)


class WorkerRegister(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    worker_id: ModelUUID
    boot_id: ModelUUID
    slot_id: ModelUUID
    pool: str = Field(max_length=128)
    model_version_ids: list[ModelUUID] = Field(min_length=1, max_length=32)
    reported_resources: ReportedResources
    runtime_sha256: Digest

    @field_validator("worker_id", "boot_id", "slot_id")
    @classmethod
    def normalize_uuid(cls, value: str) -> str:
        return str(UUID(value))

    @field_validator("boot_id")
    @classmethod
    def random_boot(cls, value: str) -> str:
        if UUID(value).version != 4:
            raise ValueError("boot identity must use a random UUID")
        return value

    @field_validator("model_version_ids")
    @classmethod
    def distinct_models(cls, values: list[str]) -> list[str]:
        normalized = [str(UUID(value)) for value in values]
        if len(set(normalized)) != len(normalized):
            raise ValueError("model versions must be distinct")
        return normalized


class ClaimRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    worker_session_id: ModelUUID
    worker_epoch: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    slot_id: ModelUUID
    request_id: ModelUUID
    max_jobs: JsonInteger = Field(ge=1, le=8)

    @field_validator("worker_epoch")
    @classmethod
    def bounded_epoch(cls, value: str) -> str:
        if int(value) > claims.BIGINT_MAX:
            raise ValueError("epoch exceeds the database bound")
        return value


class LeaseRenew(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    worker_session_id: ModelUUID
    worker_epoch: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    fence: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    phase: Literal["LOADING", "EXECUTING", "UPLOADING", "VALIDATING"]

    @field_validator("worker_epoch", "fence")
    @classmethod
    def bounded(cls, value: str) -> str:
        if int(value) > claims.BIGINT_MAX:
            raise ValueError("value exceeds the database bound")
        return value


def worker_router(config: Settings, pool: Pool | None) -> APIRouter:
    router = APIRouter()
    tenant_credentials = load_tenant_tokens(config.tenant_tokens)

    async def respond(
        request: Request,
        operation: Callable[[Pool, bytes, object], Awaitable[claims.Row]],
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
            if pool is None:
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            async with asyncio.timeout(config.operation_timeout_seconds):
                return JSONResponse(
                    content=await operation(pool, digest, await load_json(request))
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
            logger.info("Worker operation unavailable: %s", type(error).__name__)
            return error_response(
                SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            )

    @router.post("/internal/v1/workers/register", operation_id="registerWorker")
    async def register(request: Request) -> JSONResponse:
        async def operation(pool: Pool, credential: bytes, data: object) -> claims.Row:
            body = WorkerRegister.model_validate(data)
            return await claims.register(pool, credential, body.model_dump())

        return await respond(request, operation)

    @router.post("/internal/v1/claims", operation_id="claimJobs")
    async def claim(request: Request) -> JSONResponse:
        async def operation(pool: Pool, credential: bytes, data: object) -> claims.Row:
            body = ClaimRequest.model_validate(data)
            return await claims.claim(
                pool,
                credential,
                UUID(body.worker_session_id),
                int(body.worker_epoch),
                UUID(body.slot_id),
                UUID(body.request_id),
                body.max_jobs,
            )

        return await respond(request, operation)

    @router.post(
        "/internal/v1/attempts/{attempt_id}/renew", operation_id="renewAttempt"
    )
    async def renew(request: Request, attempt_id: UUID) -> JSONResponse:
        async def operation(pool: Pool, credential: bytes, data: object) -> claims.Row:
            body = LeaseRenew.model_validate(data)
            return await claims.renew(
                pool,
                credential,
                attempt_id,
                UUID(body.worker_session_id),
                int(body.worker_epoch),
                int(body.fence),
                body.phase,
            )

        return await respond(request, operation)

    return router
