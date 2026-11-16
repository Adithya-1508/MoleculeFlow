# Tasks: Repository foundation

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [x] T001 [US1] Bootstrap a clean environment in pyproject.toml, uv.lock, tests/unit/test_settings.py. Prerequisites: A01 and reviewed feature contracts. Pin tooling and dependencies, validate configuration and add a CPU-only profile.
  - Acceptance: Given a clean checkout, when the documented setup runs twice, then the second run uses identical dependency versions and checks pass.
  - Required test: TEST-M0-01. Reject missing lockfile, unsupported runtime and configuration with unbounded defaults.
  - Completion evidence: Retain setup logs, lock hash and host memory measurements.
  - Status: **PASS** on Ubuntu 24.04.5 under WSL2. The [T001 verification](../../docs/operations/t001-verification.md) retains the Linux and Windows results.

## Phase 4: User Story 2

- [x] T002 [US2] Validate planning contracts in tests/contract/test_planning.py, .github/workflows/check.yml. Prerequisites: A01 and T001. Run OpenAPI and JSON Schema validation, local link resolution and traceability coverage.
  - Acceptance: Given an invalid reference or example, when the planning validation runs, then CI fails with the file and error.
  - Required test: TEST-M0-02. Resolve every local reference and validate examples with format checking.
  - Completion evidence: Retain CI report and one intentional-negative result.
  - Status: **TEST-M0-02 PASS** locally and in GitHub Actions. Owner accepted T002 and PR #1 merged. See the [T002 report](../../docs/operations/t002-verification.md).
## Phase 5: User Story 3

- [x] T003 [US3] Prove the local storage profile in deploy/compose.yaml, tests/integration/test_bootstrap.py. Prerequisites: A01 and T002. Set a named volume and bounded connections/processes. Implement metadata-only migrations/000_bootstrap.sql, the locked runner and migration-aware readiness per [the data model](data-model.md#migration-and-readiness).
  - Acceptance: Given a PostgreSQL volume bootstrapped with migration 000, when Compose restarts PostgreSQL, then the migration record and test sentinel persist and readiness returns when every dependency is healthy.
  - Required test: TEST-M0-03. Verify missing, mismatched, partial, in-progress and unsupported migration states, and exercise rollback, repeated execution and concurrent runners.
  - Completion evidence: Retain Compose logs, readiness outcomes and timing, migration history/checksums, transaction race and rollback traces, and peak memory.
  - Status: **TEST-M0-03 PASS** on Ubuntu WSL2 and in the post-merge GitHub Actions run on `main`. PR #3 merged. See the [T003 verification report](../../docs/operations/t003-verification.md) and [M0 acceptance assessment](../../docs/operations/m0-acceptance.md).

## Final Phase: Polish and verification

- [x] Consolidate the [quickstart](quickstart.md) evidence, verify the accepted main baseline and record the constitution gate assessment. See the [M0 acceptance assessment](../../docs/operations/m0-acceptance.md).

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

