import asyncio
import logging
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from time import time
from typing import Any
from uuid import UUID

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator
from psycopg_pool import PoolTimeout, TooManyRequests
from pydantic import SecretStr
from starlette.requests import ClientDisconnect

from moleculeflow import migrations
from moleculeflow.settings import Settings
from src.moleculeflow.api.jobs import (
    authenticate,
    error_response,
    load_json,
    load_tenant_tokens,
)
from src.moleculeflow.db import transitions
from src.moleculeflow.db.submission import (
    UNAVAILABLE,
    Pool,
    SubmissionError,
    utc_timestamp,
)
from src.moleculeflow.submission_manifest import (
    UUID_PATTERN,
    canonical_bytes,
    parse_json,
)

logger = logging.getLogger(__name__)
JOBS_PATH = "/v1/jobs"
CURSOR_MAX = 2048
CURSOR_LIFETIME = 24 * 60 * 60
URLSAFE = re.compile(r"[A-Za-z0-9_-]+={0,2}", re.ASCII)
SCHEMAS = parse_json(
    (
        Path(__file__).resolve().parents[3] / "contracts/schemas/schema-bundle.json"
    ).read_bytes()
)["$defs"]


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": f"#/$defs/{name}", "$defs": SCHEMAS},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )


CANCEL = validator("Cancel")
JOB_STATE = validator("JobState")
MODEL_VERSION = validator("ModelVersion")


class JobListAccessFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            peer, method, path, protocol, status = args
            if (
                isinstance(path, str)
                and path.partition("?")[0].rstrip("/") == JOBS_PATH
            ):
                record.args = (peer, method, path.partition("?")[0], protocol, status)
        return True


ACCESS_FILTER = JobListAccessFilter()


def cursor_cipher(key: SecretStr | None) -> Fernet | None:
    if key is not None:
        try:
            value = key.get_secret_value()
            if len(value) == 44 and valid_base64(value):
                return Fernet(value.encode("ascii"))
        except ValueError:
            pass
        logger.warning("Job cursor configuration invalid")
    return None


def valid_base64(value: str) -> bool:
    return (
        URLSAFE.fullmatch(value) is not None
        and urlsafe_b64encode(urlsafe_b64decode(value)).decode("ascii") == value
    )


def invalid_cursor() -> SubmissionError:
    return SubmissionError(400, "INVALID_CURSOR", "Invalid job cursor.")


def decode_cursor(
    cipher: Fernet, token: str, tenant: UUID, state: str | None
) -> tuple[transitions.Anchor, int]:
    try:
        if len(token) > CURSOR_MAX or not valid_base64(token):
            raise ValueError
        payload = parse_json(cipher.decrypt(token.encode("ascii")))
        if (
            not isinstance(payload, list)
            or len(payload) != 7
            or type(payload[0]) is not int
            or payload[:4] != [1, JOBS_PATH, str(tenant), state]
            or type(payload[6]) is not int
            or payload[6] <= time()
        ):
            raise ValueError
        created = datetime.fromisoformat(payload[4])
        job = UUID(payload[5])
        if created.tzinfo is None or utc_timestamp(created) != payload[4]:
            raise ValueError
        return (created, job), payload[6]
    except (InvalidToken, ValueError, TypeError, AttributeError, OverflowError):
        raise invalid_cursor() from None


def lifecycle_router(config: Settings, pool: Pool | None) -> APIRouter:
    router = APIRouter()
    tokens = load_tenant_tokens(config.tenant_tokens)
    cipher = cursor_cipher(config.cursor_key)
    logging.getLogger("uvicorn.access").addFilter(ACCESS_FILTER)

    async def respond(
        request: Request,
        operation: Callable[[Pool, UUID], Awaitable[dict[str, Any]]],
    ) -> JSONResponse:
        try:
            tenant = authenticate(request, tokens)
            if pool is None:
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            async with asyncio.timeout(config.operation_timeout_seconds):
                return JSONResponse(content=await operation(pool, tenant))
        except SubmissionError as error:
            return error_response(error)
        except ClientDisconnect:
            return error_response(
                SubmissionError(400, "INVALID_REQUEST", "Incomplete request.")
            )
        except (
            migrations.MigrationError,
            psycopg.Error,
            PoolTimeout,
            TooManyRequests,
            TimeoutError,
            ValueError,
        ) as error:
            logger.info("Lifecycle dependency unavailable: %s", type(error).__name__)
            return error_response(
                SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            )

    @router.get(JOBS_PATH, operation_id="listJobs")
    async def list_jobs(request: Request) -> JSONResponse:
        async def operation(connection_pool: Pool, tenant: UUID) -> dict[str, Any]:
            if len(request.scope["query_string"]) > 8192:
                raise invalid_cursor()
            params = request.query_params
            cursors = params.getlist("cursor")
            if len(cursors) > 1 or (cursors and len(cursors[0]) > CURSOR_MAX):
                raise invalid_cursor()
            limit = params.get("limit", "50")
            state = params.get("state")
            if (
                params.keys() - {"limit", "state", "cursor"}
                or len(params.getlist("state")) > 1
                or len(params.getlist("limit")) > 1
                or re.fullmatch(r"[0-9]{1,3}", limit) is None
                or not 1 <= int(limit) <= 200
                or (state is not None and not JOB_STATE.is_valid(state))
            ):
                raise SubmissionError(
                    400, "INVALID_REQUEST", "Invalid job list parameters."
                )
            if cipher is None:
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            anchor, expires = (
                decode_cursor(cipher, cursors[0], tenant, state)
                if cursors
                else (None, int(time()) + CURSOR_LIFETIME)
            )
            items, next_anchor = await transitions.job_page(
                connection_pool, tenant, state, anchor, int(limit)
            )
            result: dict[str, Any] = {"items": items}
            if next_anchor is not None:
                created, job = next_anchor
                payload = [
                    1,
                    JOBS_PATH,
                    str(tenant),
                    state,
                    utc_timestamp(created),
                    str(job),
                    expires,
                ]
                result["next_cursor"] = cipher.encrypt(canonical_bytes(payload)).decode(
                    "ascii"
                )
            return result

        return await respond(request, operation)

    def job_identity(job_id: str) -> UUID:
        if re.fullmatch(UUID_PATTERN, job_id) is None:
            raise transitions.not_found()
        return UUID(job_id)

    @router.get(JOBS_PATH + "/{job_id}", operation_id="getJob")
    async def inspect_job(request: Request, job_id: str) -> JSONResponse:
        async def operation(connection_pool: Pool, tenant: UUID) -> dict[str, Any]:
            return await transitions.get_job(
                connection_pool, tenant, job_identity(job_id)
            )

        return await respond(request, operation)

    @router.post(JOBS_PATH + "/{job_id}/cancel", operation_id="cancelJob")
    async def cancel_job(request: Request, job_id: str) -> JSONResponse:
        async def operation(connection_pool: Pool, tenant: UUID) -> dict[str, Any]:
            identity = job_identity(job_id)
            if not CANCEL.is_valid(await load_json(request)):
                raise SubmissionError(
                    422, "VALIDATION_FAILED", "Invalid cancellation request."
                )
            return await transitions.get_job(
                connection_pool, tenant, identity, cancel=True
            )

        return await respond(request, operation)

    @router.get("/v1/models", operation_id="listModels")
    async def list_models(request: Request) -> JSONResponse:
        async def operation(connection_pool: Pool, tenant: UUID) -> dict[str, Any]:
            models = await transitions.enabled_models(connection_pool, tenant)
            if any(not MODEL_VERSION.is_valid(model) for model in models):
                logger.warning("Enabled model catalog contains invalid public metadata")
                raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            return {"items": models}

        return await respond(request, operation)

    return router
