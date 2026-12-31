from os import environ
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Settings(BaseModel):
    """Validated limits for the local CPU-only profile."""

    model_config = ConfigDict(frozen=True, strict=True, validate_default=True)

    profile: Literal["cpu"] = "cpu"
    max_processes: int = Field(default=1, ge=1, le=4)
    operation_timeout_seconds: int = Field(default=30, ge=1, le=300)
    database_dsn: SecretStr | None = Field(default=None, min_length=1)
    artifact_root: Path | None = None
    artifact_database_dsn: SecretStr | None = Field(default=None, min_length=1)
    worker_database_dsn: SecretStr | None = Field(default=None, min_length=1)
    reconciler_database_dsn: SecretStr | None = Field(default=None, min_length=1)
    max_input_bytes: int = Field(default=64 << 20, ge=1, le=64 << 20)
    tenant_artifact_bytes: int = Field(default=512 << 20, ge=0, le=64 << 30)
    tenant_upload_reservations: int = Field(default=2, ge=1, le=64)
    global_upload_reservations: int = Field(default=4, ge=1, le=128)
    upload_streams: int = Field(default=2, ge=1, le=8)
    download_streams: int = Field(default=2, ge=1, le=8)
    artifact_chunk_bytes: int = Field(default=128 << 10, ge=4096, le=256 << 10)
    global_artifact_bytes: int = Field(default=4 << 30, ge=0, le=64 << 30)
    artifact_timeout_seconds: int = Field(default=120, ge=1, le=300)
    artifact_cleanup_grace_seconds: int = Field(default=86400, ge=86400, le=2592000)
    receipt_retention_seconds: int = Field(default=604800, ge=86400, le=2592000)
    tenant_tokens: SecretStr | None = None
    cursor_key: SecretStr | None = None

    @classmethod
    def from_env(cls) -> Self:
        """Read the process environment and validate the configured limits."""
        values = {
            field: value
            for field in cls.model_fields
            if (value := environ.get(f"MOLECULEFLOW_{field.upper()}")) is not None
        }
        return cls.model_validate_strings(values)
