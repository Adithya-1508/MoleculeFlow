# Tasks: Fault tolerance and recovery

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T301 [US1] Recover abandoned attempts in src/moleculeflow/db/recovery.py, src/moleculeflow/reaper.py, migrations/003_recovery.sql. Prerequisites: M2 and reviewed feature contracts. Scan due attempts in bounded batches. Recheck fence and expiry after lock, clear active attempt, increment fence and append event.
  - Acceptance: Given an expired lease and healthy DB, when a reaper runs, then the expired attempt is closed and the job waits for retry or fails with an explicit reason.
  - Required test: TEST-M3-01. Force both lock orders. A committed unexpired renewal writes one ordered LEASE_RENEWED, and the reaper rechecks the resulting expiry. When expiry wins, the stale grant cannot revive itself or emit LEASE_RENEWED.
  - Completion evidence: Retain kill/restart timestamps and both renewal/reaper race traces with ordered event rows.
## Phase 4: User Story 2

- [ ] T302 [US2] Exhaust retries and cancel in src/moleculeflow/db/retry.py, src/moleculeflow/worker/failure.py. Prerequisites: M2 and T301. Classify stable reason codes, persist retry schedule and cap attempts. Reconcile outcome ambiguity with read/replay.
  - Acceptance: Given a retry-wait job, when cancellation wins before a claim, then the job stays CANCELLED and no new grant is issued.
  - Required test: TEST-M3-02. Separate transient DB/API errors from model validation and device OOM. Never requeue terminal jobs.
  - Completion evidence: Retain seeded property runs, retry schedule trace and exhaustion evidence.
## Phase 5: User Story 3

- [ ] T303 [US3] Recover artifact crash windows in src/moleculeflow/artifacts/gc.py, tests/fault/test_artifact_races.py. Prerequisites: M2 and T302. Use tombstone then delete outside DB transaction. Recover interrupted deletions. Verify references and pin immutable object versions.
  - Acceptance: Given a candidate contested by commit and GC, when either wins its lock first, then a published result has readable bytes or commit rejects the tombstone.
  - Required test: TEST-M3-03. Repeated deletion, lost put response and DB outage must converge without exposing partial output.
  - Completion evidence: Retain fault traces for crash before upload, after upload, after commit and during deletion.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

