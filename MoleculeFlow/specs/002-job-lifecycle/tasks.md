# Tasks: Durable job lifecycle

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [x] T101 [US1] Submit a durable job in src/moleculeflow/api/jobs.py, src/moleculeflow/db/submission.py, migrations/001_lifecycle.sql. Prerequisites: M0 and reviewed feature contracts. Create tenant, model, artifact, job, input, key and event tables. Serialize quota and key resolution on tenant row. Return only after commit.
  - Acceptance: Given a valid model and uploaded input, when I submit twice with the same key and body, then one queued job exists and both responses identify it.
  - Required test: TEST-M1-01. Same key with different normalized body fails. Concurrent submits cannot exceed quota.
  - Completion evidence: Retain two-session SQL race test, API contract evidence and restart logs.
  - Contract decision: [ADR 0002](../../docs/adr/0002-submission-manifest.md) defines the immutable submission digest and independent replay identity. Retain golden-vector and restart recomputation evidence.
  - Verification: [T101 report](../../docs/operations/t101-verification.md) records the local and remote checks. The owner accepted T101, [PR #7](https://github.com/Adithya-1508/MoleculeFlow/pull/7) merged, and [post-merge CI](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44308378666) passed.
## Phase 4: User Story 2

- [x] T102 [US2] Upload and retrieve tenant inputs in src/moleculeflow/api/artifacts.py, src/moleculeflow/artifacts/local.py. Prerequisites: M0 and T101. Use server-generated paths, bounded streaming, durability before DB registration and an unlinked orphan cleanup policy.
  - Acceptance: Given malformed, oversized or unauthorized input, when I attempt upload or retrieval, then the API rejects it and no job can reference it.
  - Required test: TEST-M1-02. Enforce streamed bytes independently of Content-Length, verify SHA-256 and prevent traversal.
  - Contract decision: [ADR 0003](../../docs/adr/0003-input-artifacts.md) defines input admission, replay, reservation accounting and Linux-local durability.
  - Completion evidence: The owner accepted T102. [PR #8](https://github.com/Adithya-1508/MoleculeFlow/pull/8) merged and [post-merge CI](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44345979809) passed. See the [verification report](../../docs/operations/t102-verification.md).
## Phase 5: User Story 3

- [x] T103 [US3] Query and cancel work in src/moleculeflow/api/lifecycle.py, src/moleculeflow/db/transitions.py. Prerequisites: M0 and T102. Use stable keyset pagination and guarded cancel transaction. M2 extends cancellation to RUNNING without changing wire shape.
  - Acceptance: Given a queued job, when I cancel twice, then the state stays CANCELLED and there is one cancellation event.
  - Required test: TEST-M1-03. Stable pagination and generic not-found for cross-tenant IDs.
  - Contract decision: [ADR 0004](../../docs/adr/0004-job-query-cancellation.md) defines cursor identity, queued cancellation audit and retention, and model discovery for the quickstart.
  - Verification: [T103 verification](../../docs/operations/t103-verification.md) records local gates, cancellation races, pagination and restart evidence. The owner accepted T103 after independent review. [PR #9](https://github.com/Adithya-1508/MoleculeFlow/pull/9) merged and [post-merge deterministic CI](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44731509614) passed 173 tests.

## Final Phase: Polish and verification

The [M1 acceptance assessment](../../docs/operations/m1-acceptance.md) records the [quickstart](quickstart.md), traceability and constitution gate review. Owner milestone sign-off and release authorization remain pending.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

