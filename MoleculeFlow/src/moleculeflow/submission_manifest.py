import json
import re
from datetime import UTC, datetime
from typing import Annotated, Any, Self

import rfc8785
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

DIGEST_PATTERN = r"^[a-f0-9]{64}$"
UUID_PATTERN = r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"
TIMESTAMP = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})[Tt]([0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.([0-9]+))?([Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def canonical_bytes(value: Any) -> bytes:
    return rfc8785.dumps(value)


def unique_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field, value in items:
        if field in result:
            raise ValueError("duplicate JSON key")
        result[field] = value
    return result


def parse_json(content: bytes) -> Any:
    try:
        value = json.loads(content.decode("utf-8"), object_pairs_hook=unique_object)
        canonical_bytes(value)
    except (ValueError, RecursionError, UnicodeError) as error:
        raise ValueError("invalid canonical JSON") from error
    return value


def normalize_deadline(value: str) -> str:
    match = TIMESTAMP.fullmatch(value)
    if match is None:
        raise ValueError("deadline requires an RFC 3339 timestamp with an offset")
    day, time, fraction, offset = match.groups()
    try:
        utc = datetime.fromisoformat(f"{day}T{time}{offset.upper()}").astimezone(UTC)
    except (ValueError, OverflowError) as error:
        raise ValueError("deadline is outside the supported UTC calendar") from error
    seconds = utc.replace(tzinfo=None).isoformat(timespec="seconds")
    trimmed = (fraction or "").rstrip("0")
    return f"{seconds}.{trimmed}Z" if trimmed else f"{seconds}Z"


def integral_number(value: object) -> object:
    # JSON Schema accepts a numeric representation with an integral value.
    return int(value) if isinstance(value, float) and value.is_integer() else value


JsonInteger = Annotated[int, BeforeValidator(integral_number)]
ModelUUID = Annotated[str, StringConstraints(pattern=UUID_PATTERN)]
Digest = Annotated[str, StringConstraints(pattern=DIGEST_PATTERN)]


class InputRef(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    artifact_id: ModelUUID
    sha256: Digest


class JobSubmit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    model_version_id: ModelUUID
    inputs: list[InputRef] = Field(min_length=1, max_length=32)
    config: dict[str, Any]
    priority: JsonInteger = Field(default=2, ge=0, le=3)
    deadline_at: str | None = None
    max_runtime_seconds: JsonInteger | None = Field(default=None, ge=1, le=86400)
    seed: JsonInteger = Field(default=0, ge=0, le=2147483647)

    @field_validator("deadline_at")
    @classmethod
    def deadline(cls, value: str | None) -> str | None:
        return normalize_deadline(value) if value is not None else None

    @model_validator(mode="after")
    def optional_fields_are_omitted(self) -> Self:
        for name in ("deadline_at", "max_runtime_seconds"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("omit optional fields instead of supplying null")
        return self


class Resources(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    cpu_millicores: int = Field(ge=1, le=128000)
    memory_bytes: int = Field(ge=1, le=9007199254740991)
    gpu_count: int = Field(ge=0, le=1)
    gpu_memory_bytes: int = Field(ge=0, le=9007199254740991)


def normalize(
    request: JobSubmit, config_schema_id: str, model_max_runtime: int
) -> dict[str, Any]:
    if config_schema_id != "mock-config-v1":
        raise ValueError("unsupported model configuration schema")
    config = {"algorithm": "sha256-input-v1", "iterations": 1} | request.config
    iterations = integral_number(config["iterations"])
    if (
        len(config) != 2
        or config["algorithm"] != "sha256-input-v1"
        or type(iterations) is not int
        or not 1 <= iterations <= 1000
    ):
        raise ValueError("invalid model configuration")
    config["iterations"] = iterations
    normalized = request.model_dump(exclude_none=True)
    normalized["model_version_id"] = request.model_version_id.lower()
    normalized["inputs"] = [
        {"artifact_id": item.artifact_id.lower(), "sha256": item.sha256}
        for item in request.inputs
    ]
    normalized["config"] = config
    normalized["max_runtime_seconds"] = min(
        request.max_runtime_seconds or model_max_runtime, model_max_runtime
    )
    return normalized


def make_manifest(
    normalized: dict[str, Any],
    model_sha256: str,
    adapter_sha256: str,
    config_schema_id: str,
    resources: dict[str, Any],
) -> bytes:
    return canonical_bytes(
        normalized
        | {
            "schema_version": 1,
            "model_sha256": model_sha256,
            "adapter_sha256": adapter_sha256,
            "config_schema_id": config_schema_id,
            "resources": Resources.model_validate(resources).model_dump(),
        }
    )
