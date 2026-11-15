# Tasks: Security hardening and release readiness

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T1001 [US1] Enforce tenant and worker boundaries in src/moleculeflow/api/auth.py, tests/security/test_boundaries.py. Prerequisites: M9 and prior gates and reviewed feature contracts. Centralize tenant and worker authorization. Apply role-scoped storage and service permissions. Validate outbound egress restrictions and audit identity.
  - Acceptance: Given a tenant token and guessed artifact, job or internal worker ID, when the client reads or mutates it, then access is denied and no data is exposed.
  - Required test: TEST-M10-01. Exercise token rotation, expired epochs, upload traversal, oversized inputs and malformed model payloads.
  - Completion evidence: Retain negative authorization and redaction results plus credential rotation trace.
## Phase 4: User Story 2

- [ ] T1002 [US2] Restore and reject stale traffic in docs/operations/restore.md, tests/deploy/test_restore.py. Prerequisites: M9 and prior gates and T1001. Restore into isolated environment, verify exact object versions and checksums, rotate pre-restore credentials, reconcile leases, record RPO/RTO.
  - Acceptance: Given a restore with an old active grant, when the old worker tries to renew or publish, then its credential is rejected and verified artifacts remain readable.
  - Required test: TEST-M10-02. Test corrupt/missing backup object, old fence values and partially restored storage.
  - Completion evidence: Retain restore timings, missing-object gate and old-session rejection evidence.
## Phase 5: User Story 3

- [ ] T1003 [US3] Assemble release evidence in deploy/release-profile.yaml, .github/workflows/release.yml, docs/operations/release.md. Prerequisites: M9 and prior gates and T1002. Build pinned images, run SBOM and vulnerability checks, record licenses and rollback drills, publish an evidence index for owner approval.
  - Acceptance: Given a pinned candidate, when CI produces artifacts, then operator documentation lists component digests, risks, tested profiles and unresolved owner decisions.
  - Required test: TEST-M10-03. Block public release on unresolved critical/high release findings or unapproved data/storage/security boundaries.
  - Completion evidence: Retain signed or digest-pinned candidate metadata and release checklist.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

