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
    tenant_tokens: SecretStr | None = None

    @classmethod
    def from_env(cls) -> Self:
        """Read the process environment and validate the configured limits."""
        values = {
            field: value
            for field in cls.model_fields
            if (value := environ.get(f"MOLECULEFLOW_{field.upper()}")) is not None
        }
        return cls.model_validate_strings(values)
