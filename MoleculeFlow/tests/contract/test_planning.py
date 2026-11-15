import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.validate_contracts import main

pytestmark = pytest.mark.m0
PROJECT = Path(__file__).resolve().parents[2]


@pytest.fixture
def snapshot(tmp_path: Path) -> Path:
    project = tmp_path / PROJECT.name
    shutil.copytree(
        PROJECT,
        project,
        ignore=shutil.ignore_patterns(
            ".venv", ".venv-*", "__pycache__", ".*cache", ".tmp", ".env*"
        ),
    )
    for filename in ("AGENTS.md", "LICENSE", ".gitattributes"):
        shutil.copy2(PROJECT.parent / filename, tmp_path)
    return project


def test_planning_contracts() -> None:
    completed = subprocess.run(
        [sys.executable, "scripts/validate_contracts.py"], cwd=PROJECT, check=False
    )
    assert completed.returncode == 0


@pytest.mark.parametrize(
    ("artifact", "original", "replacement", "rule", "location"),
    [
        (
            "contracts/openapi.yaml",
            "openapi: 3.1.0",
            "openapi: 3.0.0",
            "OpenAPI 3.1",
            "openapi",
        ),
        (
            "contracts/openapi.yaml",
            "  title: MoleculeFlow control and worker API\n",
            "",
            "OpenAPI 3.1",
            "/info",
        ),
        (
            "contracts/openapi.yaml",
            "#/components/schemas/Health",
            "#/components/schemas/MissingHealth",
            "reference",
            "/$ref",
        ),
        (
            "contracts/openapi.yaml",
            "#/components/schemas/Health",
            "https://unreachable.invalid/health.yaml",
            "reference",
            "/$ref",
        ),
        (
            "contracts/schemas/mock-config.schema.json",
            '"MockConfig": {\n      "type": "object"',
            '"MockConfig": {\n      "type": "invalid"',
            "JSON Schema",
            "/$defs/MockConfig/type",
        ),
        (
            "contracts/schemas/schema-bundle.json",
            '"$defs": {',
            '"$defs": false, "$other": {',
            "JSON Schema",
            "/$defs",
        ),
        (
            "contracts/examples/lease-renewed-event.json",
            "2026-11-12T08:01:15Z",
            "not-a-timestamp",
            "example format",
            "/lease_expires_at",
        ),
        (
            "contracts/openapi.yaml",
            "              $ref: '#/components/schemas/LeaseRenew'\n",
            "              $ref: '#/components/schemas/LeaseRenew'\n"
            '            example: {worker_session_id: invalid, worker_epoch: "1",'
            ' fence: "2", phase: EXECUTING}\n',
            "example format",
            "/example/worker_session_id",
        ),
        (
            "contracts/schemas/job.schema.json",
            '"QUEUED"',
            '"PENDING"',
            "schema consistency",
            "/$defs/JobState",
        ),
        (
            "contracts/events.md",
            "ATTEMPT_CLAIMED, LEASE_RENEWED,",
            "ATTEMPT_CLAIMED, LEASE_EXTENDED,",
            "event consistency",
            "Required types",
        ),
        (
            "specs/001-foundation/traceability.csv",
            "NFR-M0-02,TEST-M0-02,T002",
            "NFR-M0-02,TEST-M0-03,T002",
            "traceability",
            "NFR-M0-02",
        ),
        (
            "contracts/README.md",
            "(openapi.yaml)",
            "(missing-openapi.yaml)",
            "local link",
            "missing-openapi.yaml",
        ),
    ],
)
def test_rejects_contract_violation(
    snapshot: Path,
    capsys: pytest.CaptureFixture[str],
    artifact: str,
    original: str,
    replacement: str,
    rule: str,
    location: str,
) -> None:
    path = snapshot / artifact
    content = path.read_text(encoding="utf-8")
    assert original in content
    path.write_text(content.replace(original, replacement, 1), encoding="utf-8")
    assert main([str(snapshot)]) == 1
    error = capsys.readouterr().err
    assert artifact in error
    assert rule in error
    assert location in error


def test_resolves_relative_reference(snapshot: Path) -> None:
    path = snapshot / "contracts/openapi.yaml"
    content = path.read_text(encoding="utf-8")
    path.write_text(
        content.replace("#/components/schemas/Health", "health.yaml#/shape", 1),
        encoding="utf-8",
    )
    path.with_name("health.yaml").write_text(
        "shape: {type: object}\n", encoding="utf-8"
    )
    assert main([str(snapshot)]) == 0


@pytest.mark.parametrize("delete", [False, True], ids=["changed", "missing"])
def test_upstream_integrity(
    snapshot: Path, capsys: pytest.CaptureFixture[str], delete: bool
) -> None:
    artifact = ".specify/templates/spec-template.md"
    path = snapshot / artifact
    if delete:
        path.unlink()
    else:
        path.write_bytes(path.read_bytes() + b"\n")
    assert main([str(snapshot)]) == 1
    error = capsys.readouterr().err
    assert artifact in error
    assert "upstream integrity" in error
