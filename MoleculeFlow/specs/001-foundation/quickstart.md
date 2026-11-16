# Validation Quickstart: Repository foundation

Run TEST-M0-01 and TEST-M0-02 with the locked CPU-only Python environment.
TEST-M0-03 adds the Compose and storage checks below.
The [M0 acceptance assessment](../../docs/operations/m0-acceptance.md)
links the retained local and GitHub Actions results.

### TEST-M0-01 — Bootstrap a clean environment

Given a clean checkout, when the documented setup runs twice, then the second run uses identical dependency versions and checks pass.

Negative case: Reject missing lockfile, unsupported runtime and configuration with unbounded defaults.

Evidence: Retain setup logs, lock hash and host memory measurements.

### TEST-M0-02 — Validate planning contracts

Given an invalid reference or example, when the planning validation runs, then CI fails with the file and error.

From `MoleculeFlow/`, follow the [T002 planning checks](../../docs/operations/development.md#t002-planning-checks).
Run `uv run --no-sync pytest -q tests/contract/test_planning.py` to verify
the canonical tree and the isolated negative fixtures.

Negative cases: A dangling local reference or a format-invalid example must fail validation with the affected artifact and diagnostic.

Evidence: Retain CI report and one intentional-negative result.

### TEST-M0-03 — Prove the local storage profile

Given a PostgreSQL volume bootstrapped with migration 000, when Compose restarts PostgreSQL, then the migration record and test sentinel persist and readiness returns when every dependency is healthy.

With connectivity healthy, observe HTTP 503 for absent ledger, missing bootstrap row, schema/checksum mismatch, partial bootstrap objects, unsupported or newer versions, and an exclusive migration lock held by another session. Observe readiness only for an exact supported ledger and healthy configured dependencies.

Force failure between bootstrap DDL and ledger insertion. Verify both roll back and an ordinary rerun can finish. Start two runners on one fresh database. Hold the first runner at a barrier with the migration lock, then let the second wait for that lock. Verify exactly one bootstrap commits and the waiting runner observes it as already applied. Run twice again and verify the same ledger row, checksum and applied timestamp.

Evidence: Retain Compose logs, readiness outcomes and timing, migration history/checksums, transaction race and rollback traces, and peak memory.

## Bootstrap sequence

1. Follow the [locked bootstrap](../../docs/operations/development.md#t001-cpu-only-bootstrap) on Linux or WSL2 with CPython 3.12.13 and uv 0.11.17. Verify the Linux amd64 Docker engine for TEST-M0-03.
2. Run the locked sync, static checks and unit tests from that bootstrap. Repeat in a second clean tree for TEST-M0-01. Run `uv run --no-sync python scripts/validate_contracts.py` and the contract tests above for TEST-M0-02.
3. Follow the [T003 development instructions](../../docs/operations/development.md#t003-postgresql-foundation) to check PostgreSQL connectivity and HTTP readiness before and after migration 000.
4. Run `bash scripts/verify_postgres.sh -m m0`. This starts PostgreSQL in an isolated Compose project, waits for health and runs the M0 suite with `uv run --no-sync pytest -m m0`. The persistence test restarts PostgreSQL and verifies the ledger, test-only sentinel and readiness. The harness removes the containers and retains the named volume.
5. Run `bash scripts/verify_postgres.sh tests/integration/test_bootstrap.py -k restart_persistence` to reproduce the persistence journey in a fresh isolated project. Retain Python, uv, Docker and image versions, timestamped Docker service-memory samples across startup and tests, the observed sampling intervals, WSL2 cap, physical free disk and host observations. PostgreSQL is the sole Compose service. The HTTP tests run the application inside pytest. Evaluate the [approved resource budget](../../docs/operations/development.md).

Document CPU architecture and supported image platform. Collect Windows/WSL2 evidence for the 8 GB budget and Linux CI evidence independently.
