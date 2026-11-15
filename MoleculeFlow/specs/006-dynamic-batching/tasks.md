# Tasks: Dynamic batching and inference optimization

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T501 [US1] Run compatible work together in src/moleculeflow/scheduling/batch.py, src/moleculeflow/worker/cohort.py. Prerequisites: M4 and reviewed feature contracts. Select anchor by approved scheduler. Greedily add compatible candidates subject to predicted memory and deadline. Reserve cohort in one ordered DB transaction.
  - Acceptance: Given eight compatible mock jobs, when an eligible worker claims a cohort, then every item receives its own fence and exact output bytes.
  - Required test: TEST-M5-01. Reject incompatible tenants, versions, precision, shape, invalid size or missing profile.
  - Completion evidence: Retain batch equivalence and compatibility test reports.
## Phase 4: User Story 2

- [ ] T502 [US2] Cancel one member in src/moleculeflow/worker/batch_results.py, tests/fault/test_cohort.py. Prerequisites: M4 and T501. Map keyed attempt outcomes, discard cancelled output and keep one slot generation until verified cleanup.
  - Acceptance: Given a three-item cohort, when the middle job is cancelled, then its result is rejected and the other jobs may succeed.
  - Required test: TEST-M5-02. Missing, duplicated or reordered adapter item IDs must never publish under another job.
  - Completion evidence: Retain forced cancellation and invalid adapter-output traces.
## Phase 5: User Story 3

- [ ] T503 [US3] Evaluate optimization in benchmarks/batch_policy.yaml, tests/integration/test_batch_wait.py. Prerequisites: M4 and T502. Use no-transaction wait bounded by min(anchor enqueue +25ms, deadline minus predicted run), report misses and batch sizes.
  - Acceptance: Given identical arrivals and resource bounds, when each policy runs, then metrics quantify successful items per worker-second and queue delay.
  - Required test: TEST-M5-03. Overloaded or infeasible deadline anchor runs alone. Boltz stays batch size one.
  - Completion evidence: Retain batch timeline, per-policy report and activation decision.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

