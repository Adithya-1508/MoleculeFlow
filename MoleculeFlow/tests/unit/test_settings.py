import pytest
from pydantic import ValidationError

from moleculeflow.settings import Settings

pytestmark = pytest.mark.m0


@pytest.fixture(autouse=True)
def clean_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "MOLECULEFLOW_PROFILE",
        "MOLECULEFLOW_MAX_PROCESSES",
        "MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_cpu_defaults() -> None:
    settings = Settings.from_env()
    assert settings.profile == "cpu"
    assert settings.max_processes == 1
    assert settings.operation_timeout_seconds == 30


@pytest.mark.parametrize(("processes", "timeout"), [(1, 1), (4, 300)])
def test_accepts_boundaries(
    monkeypatch: pytest.MonkeyPatch, processes: int, timeout: int
) -> None:
    monkeypatch.setenv("MOLECULEFLOW_PROFILE", "cpu")
    monkeypatch.setenv("MOLECULEFLOW_MAX_PROCESSES", str(processes))
    monkeypatch.setenv("MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS", str(timeout))

    settings = Settings.from_env()
    assert settings.max_processes == processes
    assert settings.operation_timeout_seconds == timeout


@pytest.mark.parametrize(
    ("name", "value", "field"),
    [
        ("MOLECULEFLOW_PROFILE", "gpu", "profile"),
        ("MOLECULEFLOW_MAX_PROCESSES", "0", "max_processes"),
        ("MOLECULEFLOW_MAX_PROCESSES", "5", "max_processes"),
        ("MOLECULEFLOW_MAX_PROCESSES", "1.5", "max_processes"),
        ("MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS", "-1", "operation_timeout_seconds"),
        ("MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS", "301", "operation_timeout_seconds"),
        ("MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS", "inf", "operation_timeout_seconds"),
        ("MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS", "", "operation_timeout_seconds"),
    ],
)
def test_rejects_invalid_environment_settings(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, field: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError) as caught:
        Settings.from_env()
    assert caught.value.errors()[0]["loc"] == (field,)
