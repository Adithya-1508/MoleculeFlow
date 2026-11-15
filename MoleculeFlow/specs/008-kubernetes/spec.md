# Feature Specification: Kubernetes deployment and scaling

**Feature Branch**: `008-kubernetes`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M7.

## User Scenarios & Testing

### User Story 1 — Deploy the CPU reference (Priority: P1)

As an operator I can run the durable mock lifecycle on a clean Kubernetes cluster.

**Why this priority**: Deploy the CPU reference is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M7-01.

**Acceptance scenario**: Given a fresh cluster and the CPU deployment, when migrations and workloads become ready, then a submitted job succeeds and persists across API restart.
### User Story 2 — Scale and drain supervisors (Priority: P2)

As an operator I can add capacity and drain workers without losing accepted jobs.

**Why this priority**: Scale and drain supervisors is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M7-02.

**Acceptance scenario**: Given four CPU workers, when a busy worker is drained or killed, then no new claim is accepted by that worker and work completes or becomes retryable.
### User Story 3 — Validate device and backup boundaries (Priority: P3)

As an operator I can verify exclusive GPU capacity and recover the reference deployment.

**Why this priority**: Validate device and backup boundaries is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M7-03.

**Acceptance scenario**: Given a certified GPU node or CPU-only restore test, when an old worker restarts or storage restores, then stale authority is rejected and referenced objects verify.

### Edge Cases

- Bad migrations or missing artifact backend prevent readiness. Do not delete PVC on rollout.
- API replicas require shared storage. Autoscaling optional after queue metrics and DB headroom evidence.
- GPU test is conditional on hardware; shared storage subject to provider approval.

## Requirements

**Scope**: Deploy and scale supervised workers on Kubernetes while preserving drain, recovery and shared artifact correctness.  
**Dependencies**: M3, M4.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M7-01**: As an operator I can run the durable mock lifecycle on a clean Kubernetes cluster.
- **FR-M7-02**: As an operator I can add capacity and drain workers without losing accepted jobs.
- **FR-M7-03**: As an operator I can verify exclusive GPU capacity and recover the reference deployment.

### Non-functional Requirements

- **NFR-M7-01**: Bad migrations or missing artifact backend prevent readiness. Do not delete PVC on rollout.
- **NFR-M7-02**: API replicas require shared storage. Autoscaling optional after queue metrics and DB headroom evidence.
- **NFR-M7-03**: GPU test is conditional on hardware; shared storage subject to provider approval.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
