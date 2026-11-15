# Feature Specification: Dynamic batching and inference optimization

**Feature Branch**: `006-dynamic-batching`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M5.

## User Scenarios & Testing

### User Story 1 — Run compatible work together (Priority: P1)

As a scientist I can opt into batching for a supported model and receive my own independent output.

**Why this priority**: Run compatible work together is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M5-01.

**Acceptance scenario**: Given eight compatible mock jobs, when an eligible worker claims a cohort, then every item receives its own fence and exact output bytes.
### User Story 2 — Cancel one member (Priority: P2)

As a scientist I can cancel my item during a shared run without cancelling others.

**Why this priority**: Cancel one member is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M5-02.

**Acceptance scenario**: Given a three-item cohort, when the middle job is cancelled, then its result is rejected and the other jobs may succeed.
### User Story 3 — Evaluate optimization (Priority: P3)

As an engineer I can compare dynamic batching with fixed windows and single-item inference.

**Why this priority**: Evaluate optimization is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M5-03.

**Acceptance scenario**: Given identical arrivals and resource bounds, when each policy runs, then metrics quantify successful items per worker-second and queue delay.

### Edge Cases

- Reject incompatible tenants, versions, precision, shape, invalid size or missing profile.
- Missing, duplicated or reordered adapter item IDs must never publish under another job.
- Overloaded or infeasible deadline anchor runs alone. Boltz stays batch size one.

## Requirements

**Scope**: Group compatible mock jobs into bounded cohorts while preserving independent job identity, cancellation and result publication.  
**Dependencies**: M4.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M5-01**: A scientist MUST be able to opt into batching for a supported model and receive my own independent output.
- **FR-M5-02**: A scientist MUST be able to cancel my item during a shared run without cancelling others.
- **FR-M5-03**: As an engineer I can compare dynamic batching with fixed windows and single-item inference.

### Non-functional Requirements

- **NFR-M5-01**: Reject incompatible tenants, versions, precision, shape, invalid size or missing profile.
- **NFR-M5-02**: Missing, duplicated or reordered adapter item IDs must never publish under another job.
- **NFR-M5-03**: Overloaded or infeasible deadline anchor runs alone. Boltz stays batch size one.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
