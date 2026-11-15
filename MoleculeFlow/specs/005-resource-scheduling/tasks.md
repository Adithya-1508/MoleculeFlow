# Tasks: Resource-aware scheduling

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T401 [US1] Respect physical placement in src/moleculeflow/scheduling/eligibility.py, migrations/004_profiles.sql. Prerequisites: M3 and reviewed feature contracts. Persist approved CPU/memory/VRAM envelopes and operator-pinned profile versions. Revalidate at claim and hold the slot across child lifetime.
  - Acceptance: Given a GPU job and CPU worker, when the worker polls, then it receives no incompatible assignment and a compatible worker can later claim.
  - Required test: TEST-M4-01. Reject worker capability inflation and preserve quarantine until occupant exit.
  - Completion evidence: Retain mixed-pool grant trace and oversubscription rejection.
## Phase 4: User Story 2

- [ ] T402 [US2] Compare deadline policies in src/moleculeflow/scheduling/policies.py, tests/unit/test_policies.py. Prerequisites: M3 and T401. Use cold-load and upload estimates, tie by enqueue timestamp and job UUID, log bounded reason.
  - Acceptance: Given equal-capacity workers and held-out workload, when FIFO, EDF and least slack are replayed, then rankings follow declared policy and misses are counted.
  - Required test: TEST-M4-02. Missing or stale profile cannot authorize unprofiled GPU shapes. Negative slack is best effort.
  - Completion evidence: Retain deterministic decisions and calibration histogram.
## Phase 5: User Story 3

- [ ] T403 [US3] Bound queue pressure in src/moleculeflow/scheduling/fairness.py, tests/integration/test_placement.py. Prerequisites: M3 and T402. Rotate candidate cursor, age oldest jobs, account for capacity transactionally, expose old job age.
  - Acceptance: Given sustained mixed tenants, when a tenant exceeds its quota, then its submission returns 429 and other tenants retain eligible capacity.
  - Required test: TEST-M4-03. A locked or incompatible prefix must not hide eligible jobs indefinitely.
  - Completion evidence: Retain quota race and held-out fairness results.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

