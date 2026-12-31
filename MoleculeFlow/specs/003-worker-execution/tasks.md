# Tasks: Distributed worker execution

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T201 [US1] Register and claim in src/moleculeflow/api/workers.py, src/moleculeflow/db/claims.py, migrations/004_worker_claims.sql. Prerequisites: M1 and reviewed feature contracts. Use server-authorized pool, registration epoch, short SKIP LOCKED claim transaction and receipt.
  - Acceptance: Given two workers polling a single queued job, when they race, then exactly one live grant exists.
  - Required test: TEST-M2-01. Replay a lost claim response without assigning new work. A replaced boot cannot mutate current jobs.
  - Completion evidence: Retain two-process claims, replay and epoch rejection transcripts.
## Phase 4: User Story 2

- [ ] T202 [US2] Execute deterministic mock in src/moleculeflow/worker/supervisor.py, src/moleculeflow/adapters/mock.py. Prerequisites: M1 and T201. Use isolated child execution, independent renewals, monotonic deadline guard and bounded polling. Implement guarded renewal and its transactional audit event with the M2 worker endpoint.
  - Acceptance: Given equal canonical inputs and settings, when jobs run on different mock workers, then output bytes match and manifests identify both runs.
  - Required test: TEST-M2-02. Verify child limits and cleanup, renewal atomicity and rollback, stale and expired rejection, and event order and duplicate handling.
  - Completion evidence: Retain canonical output hash, fixture manifest, cancellation cleanup logs and PostgreSQL renewal/audit traces.
## Phase 5: User Story 3

- [ ] T203 [US3] Publish verified results in src/moleculeflow/api/results.py, src/moleculeflow/db/publication.py. Prerequisites: M1 and T202. Lock current state and candidates, verify identifiers and post-lock DB time, publish result, event and terminal transition atomically.
  - Acceptance: Given an accepted commit with a lost response, when the same attempt replays the manifest, then it receives the published result and there is one result record.
  - Required test: TEST-M2-03. Reject stale fences, incorrect candidate owner, inconsistent digest and cancel-first race.
  - Completion evidence: Retain forced commit/cancel orderings and checksum verification report.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

