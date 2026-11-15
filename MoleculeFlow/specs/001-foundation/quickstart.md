# Validation Quickstart: Repository foundation

Run TEST-M0-01 and TEST-M0-02 with the locked CPU-only Python environment.
TEST-M0-03 adds the Compose and storage checks below.

### TEST-M0-01 — Bootstrap a clean environment

Given a clean checkout, when the documented setup runs twice, then the second run uses identical dependency versions and checks pass.

Negative case: Reject missing lockfile, unsupported runtime and configuration with unbounded defaults.

Evidence: Retain setup logs, lock hash and host memory measurements.

### TEST-M0-02 — Validate planning contracts

Given an invalid reference or example, when the planning validation runs, then CI fails with the file and error.

From `MoleculeFlow/`, follow the [T002 planning checks](../../docs/operations/development.md#t002-planning-checks).
Run `uv run --no-sync pytest -q tests/contract/test_planning.py` to verify
the canonical tree and the isolated negative fixtures.

Negative case: Resolve every local reference and validate examples with format checking.

Evidence: Retain CI report and one intentional-negative result.

### TEST-M0-03 — Prove the local storage profile

Given a PostgreSQL volume bootstrapped with migration 000, when Compose restarts PostgreSQL, then the migration record and test sentinel persist and readiness returns when every dependency is healthy.

With connectivity healthy, observe HTTP 503 for absent ledger, missing bootstrap row, schema/checksum mismatch, partial bootstrap objects, unsupported or newer versions, and an exclusive migration lock held by another session. Observe readiness only for an exact supported ledger and healthy configured dependencies.

Force failure between bootstrap DDL and ledger insertion. Verify both roll back and an ordinary rerun can finish. Start two runners on one fresh database. Hold the first runner at a barrier with the migration lock, then let the second wait for that lock. Verify exactly one bootstrap commits and the waiting runner observes it as already applied. Run twice again and verify the same ledger row, checksum and applied timestamp.

Evidence: Retain Compose logs, readiness outcomes and timing, migration history/checksums, transaction race and rollback traces, and peak memory.

## Bootstrap sequence to implement

1. Install Python 3.12 and uv on Linux or WSL2 and verify Docker's Linux engine.
2. Run `uv sync --locked --all-groups` and `uv run ruff check .`. Run schema checks using the locked development dependencies.
3. Run `docker compose -f deploy/compose.yaml up -d postgres` and wait for its configured health check. Confirm connectivity without migration readiness, then run the bootstrap migration runner.
4. Run `uv run pytest -m m0`. Record Python, uv, Docker and image versions and sampled peak combined service memory across startup and tests. Record synchronized service-memory samples using docker stats, the sample interval, the host observations, the WSL2 cap and starting free disk. Evaluate the [approved resource budget](../../docs/operations/development.md).
5. Restart PostgreSQL and verify the ledger and the test-only sentinel. Recheck readiness. Tear down containers without removing the named volume. Confirm setup can repeat against a new isolated project name.

Document CPU architecture and supported image platform. Collect Windows/WSL2 evidence for the 8 GB budget and Linux CI evidence independently.
