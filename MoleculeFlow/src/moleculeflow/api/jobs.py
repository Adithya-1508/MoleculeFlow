import asyncio
import logging
import re
from hashlib import sha256
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout, TooManyRequests
from pydantic import SecretStr, ValidationError
from starlette.requests import ClientDisconnect

from moleculeflow import migrations
from moleculeflow.settings import Settings
from src.moleculeflow.db.submission import UNAVAILABLE, Pool, SubmissionError, admit
from src.moleculeflow.submission_manifest import JobSubmit, parse_json

logger = logging.getLogger(__name__)
BODY_LIMIT = 256 * 1024
KEY = re.compile(r"[!-~]{1,128}", re.ASCII)
TOKEN = re.compile(r"[A-Za-z0-9._~+/-]{32,256}={0,2}", re.ASCII)


def load_tenant_tokens(raw: SecretStr | None) -> dict[bytes, UUID | None]:
    if raw is None:
        return {}
    try:
        bindings = parse_json(raw.get_secret_value().encode("utf-8"))
        if not isinstance(bindings, dict):
            raise ValueError
        result: dict[bytes, UUID | None] = {}
        for token, binding in bindings.items():
            if TOKEN.fullmatch(token) is None or not isinstance(binding, dict):
                raise ValueError
            digest = sha256(token.encode("ascii")).digest()
            if binding == {"role": "operator"}:
                result[digest] = None
            elif (
                binding.keys() == {"role", "tenant_id"} and binding["role"] == "tenant"
            ):
                tenant_id = binding["tenant_id"]
                if not isinstance(tenant_id, str):
                    raise ValueError
                result[digest] = UUID(tenant_id)
            else:
                raise ValueError
        return result
    except (ValueError, UnicodeError):
        raise ValueError("invalid tenant token configuration") from None


def authenticate(request: Request, bindings: dict[bytes, UUID | None]) -> UUID:
    values = request.headers.getlist("authorization")
    if len(values) == 1:
        scheme, _, token = values[0].partition(" ")
        if scheme.lower() == "bearer" and TOKEN.fullmatch(token):
            digest = sha256(token.encode("ascii")).digest()
            if digest in bindings:
                tenant = bindings[digest]
                if tenant is None:
                    raise SubmissionError(
                        403, "FORBIDDEN", "Submission is not allowed."
                    )
                return tenant
    raise SubmissionError(
        401, "UNAUTHENTICATED", "Valid bearer credentials are required."
    )


async def load_json(request: Request) -> object:
    values = request.headers.getlist("content-type")
    if (
        len(values) != 1
        or values[0].partition(";")[0].strip().lower() != "application/json"
    ):
        raise SubmissionError(415, "UNSUPPORTED_MEDIA_TYPE", "Use application/json.")
    body = bytearray()
    async for chunk in request.stream():
        if len(chunk) > BODY_LIMIT - len(body):
            raise SubmissionError(
                413, "BODY_TOO_LARGE", "The request body exceeds 256 KiB."
            )
        body.extend(chunk)
    try:
        return parse_json(bytes(body))
    except ValueError as error:
        raise SubmissionError(
            400, "INVALID_REQUEST", "Invalid JSON request body."
        ) from error


async def load_body(request: Request) -> JobSubmit:
    data = await load_json(request)
    try:
        return JobSubmit.model_validate(data)
    except ValidationError as error:
        raise SubmissionError(
            422, "VALIDATION_FAILED", "Invalid job submission."
        ) from error


def error_response(error: SubmissionError) -> JSONResponse:
    headers = {}
    if error.status in {429, 503}:
        headers["Retry-After"] = "1"
    if error.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        status_code=error.status,
        headers=headers,
        content={
            "code": error.code,
            "message": str(error),
            "request_id": str(uuid4()),
            "retryable": error.status in {429, 503},
            "details": [],
        },
    )


def job_router(config: Settings, pool: Pool | None) -> APIRouter:
    router = APIRouter()
    tokens = load_tenant_tokens(config.tenant_tokens)
    verification_slots = asyncio.Semaphore(2)

    @router.post("/v1/jobs", operation_id="submitJob", response_model=None)
    async def post_job(request: Request) -> JSONResponse:
        try:
            tenant = authenticate(request, tokens)
            keys = request.headers.getlist("idempotency-key")
            if len(keys) != 1 or KEY.fullmatch(keys[0]) is None:
                raise SubmissionError(
                    400, "INVALID_REQUEST", "A valid Idempotency-Key is required."
                )
            async with asyncio.timeout(config.operation_timeout_seconds):
                body = await load_body(request)
                if pool is None:
                    raise SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
                created, job = await admit(
                    pool,
                    config.artifact_root,
                    verification_slots,
                    config.operation_timeout_seconds,
                    tenant,
                    keys[0],
                    body,
                )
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
            OSError,
            ValueError,
        ) as error:
            logger.info("Job submission unavailable: %s", type(error).__name__)
            return error_response(
                SubmissionError(503, "STORAGE_UNAVAILABLE", UNAVAILABLE)
            )
        if created:
            return JSONResponse(
                status_code=201,
                content=job,
                headers={"Location": f"/v1/jobs/{job['job_id']}"},
            )
        return JSONResponse(status_code=200, content=job)

    return router
