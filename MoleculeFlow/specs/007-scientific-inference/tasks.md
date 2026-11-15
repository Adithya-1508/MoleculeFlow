# Tasks: Scientific model integration

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T601 [US1] Inspect reproducibility in src/moleculeflow/adapters/manifest.py, tests/contract/test_provenance.py. Prerequisites: M3, M4 and reviewed feature contracts. Bind resolved and observed execution facts at commit. Verify manifest digest and exact artifact digests.
  - Acceptance: Given two pinned mock runs, when I read result manifests, then output bytes match and run-specific provenance identifies each execution.
  - Required test: TEST-M6-01. A changed weight, config or input digest changes execution identity.
  - Completion evidence: Retain known-answer fixture, provenance payload and digest-change cases.
## Phase 4: User Story 2

- [ ] T602 [US2] Integrate a pinned Boltz adapter in src/moleculeflow/adapters/boltz.py, tests/scientific/test_boltz.py. Prerequisites: M3, M4 and T601. Pin package, model, weights, CUDA runtime and allowed flags. Verify checkpoint digests before load. Isolate subprocess and declare max batch one.
  - Acceptance: Given approved hardware and a pinned model/checkpoint, when a public fixture runs, then parsed structure identifiers, finite coordinates and expected confidence fields pass validation.
  - Required test: TEST-M6-02. No arbitrary paths or pickle from user. Do not send sequences to remote MSA. Keep affinity opt-in and separately validated.
  - Completion evidence: Retain fixture license, hashes, validation and hardware manifest.
## Phase 5: User Story 3

- [ ] T603 [US3] Certify resource and repeatability envelopes in benchmarks/scientific-profile.yaml, tests/scientific/test_profile.py. Prerequisites: M3, M4 and T602. Use bounded shape buckets, 20 measured samples per proposed profile, reserved-memory headroom, same-stack tolerance and held-out runs.
  - Acceptance: Given a target device and bounded fixtures, when cold and warm repeats run, then runtime and peak VRAM measurements support explicit acceptance limits.
  - Required test: TEST-M6-03. Unsupported or OOM profile remains disabled. A CPU-only machine runs contract and fixture tests and marks GPU evidence pending.
  - Completion evidence: Retain runtime/VRAM samples and approved tolerance or pending certification.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

