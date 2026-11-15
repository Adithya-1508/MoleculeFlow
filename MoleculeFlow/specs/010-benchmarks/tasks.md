# Tasks: Performance benchmarking and reliability validation

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T901 [US1] Run reproducible load comparisons in benchmarks/load.py, benchmarks/analysis.py, tests/benchmark/test_accounting.py. Prerequisites: M5, M6, M7, M8 and reviewed feature contracts. Record intended arrivals, actual sends, admission, attempt and terminal timings. Bootstrap paired estimates. Plot utilization and saturation.
  - Acceptance: Given pinned seeds and equal resources, when FIFO, EDF and least slack runs finish, then the report compares on-time success and tail wait with uncertainty.
  - Required test: TEST-M9-01. Include rejected, timed out, failed and unfinished jobs in outcome accounting. Avoid coordinated omission.
  - Completion evidence: Retain manifests, raw runs and a report showing baseline and policy deltas.
## Phase 4: User Story 2

- [ ] T902 [US2] Run the fault matrix in benchmarks/faults.py, tests/fault/test_failure_matrix.py. Prerequisites: M5, M6, M7, M8 and T901. Inject crash with barriers around transaction boundaries. Track terminal or retry eligibility and compare to the recovery bound.
  - Acceptance: Given the W4 fault points, when a trial completes, then every acknowledged ID exists and has at most one published result.
  - Required test: TEST-M9-02. Restart reaper, expire leases during lock contention and replay lost responses. Record unresolved outcome separately from known abort.
  - Completion evidence: Retain per-fault replay seed, trace and invariant checks.
## Phase 5: User Story 3

- [ ] T903 [US3] Publish resource and cost evidence in benchmarks/report.py, tests/benchmark/test_report.py. Prerequisites: M5, M6, M7, M8 and T902. Summarize p50/p95/p99, queue wait, GPU memory/utilization, claim overhead, failure classes, recovery and estimated cost per success.
  - Acceptance: Given measured workload and declared rates, when report generation runs, then every throughput and cost claim is tied to raw device time and success counts.
  - Required test: TEST-M9-03. Simulated GPU runs are labeled separately. Missing GPU hardware leaves certification pending.
  - Completion evidence: Retain reports with hardware manifest, runtime budget and data checks.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

