# Tasks: Kubernetes deployment and scaling

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T701 [US1] Deploy the CPU reference in deploy/k8s/base/kustomization.yaml, tests/deploy/test_cpu_cluster.py. Prerequisites: M3, M4 and reviewed feature contracts. Pin image digests, run ordered migration, mount named PVC, set process liveness and dependency readiness.
  - Acceptance: Given a fresh cluster and the CPU deployment, when migrations and workloads become ready, then a submitted job succeeds and persists across API restart.
  - Required test: TEST-M7-01. Bad migrations or missing artifact backend prevent readiness. Do not delete PVC on rollout.
  - Completion evidence: Retain rendered manifests, rollout output and restart evidence.
## Phase 4: User Story 2

- [ ] T702 [US2] Scale and drain supervisors in deploy/k8s/overlays/scaled/kustomization.yaml, tests/deploy/test_drain.py. Prerequisites: M3, M4 and T701. Stop claims on SIGTERM, renew within bounded grace, confirm subprocess termination or let reaper recover. Limit rollout surge and DB pools.
  - Acceptance: Given four CPU workers, when a busy worker is drained or killed, then no new claim is accepted by that worker and work completes or becomes retryable.
  - Required test: TEST-M7-02. API replicas require shared storage. Autoscaling optional after queue metrics and DB headroom evidence.
  - Completion evidence: Retain scale/drain traces and object reads from alternating replicas.
## Phase 5: User Story 3

- [ ] T703 [US3] Validate device and backup boundaries in deploy/k8s/overlays/gpu/kustomization.yaml, tests/deploy/test_restore_profile.py. Prerequisites: M3, M4 and T702. Request exclusive device, label compatible nodes, disable GPU sharing, document PVC/object backup and pre-restore worker fencing.
  - Acceptance: Given a certified GPU node or CPU-only restore test, when an old worker restarts or storage restores, then stale authority is rejected and referenced objects verify.
  - Required test: TEST-M7-03. GPU test is conditional on hardware; shared storage subject to provider approval.
  - Completion evidence: Retain resource allocation, restore evidence and unsupported profile notes.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

