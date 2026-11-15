# Feature Specification: Resource-aware scheduling

**Feature Branch**: `005-resource-scheduling`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M4.

## User Scenarios & Testing

### User Story 1 — Respect physical placement (Priority: P1)

As an operator I can submit distinct CPU and GPU model jobs and observe execution only on compatible approved devices.

**Why this priority**: Respect physical placement is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M4-01.

**Acceptance scenario**: Given a GPU job and CPU worker, when the worker polls, then it receives no incompatible assignment and a compatible worker can later claim.
### User Story 2 — Compare deadline policies (Priority: P2)

As a scientist I can use a soft deadline and observe profile-based decisions.

**Why this priority**: Compare deadline policies is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M4-02.

**Acceptance scenario**: Given equal-capacity workers and held-out workload, when FIFO, EDF and least slack are replayed, then rankings follow declared policy and misses are counted.
### User Story 3 — Bound queue pressure (Priority: P3)

As an operator I can enforce tenant quotas and avoid starving aged eligible jobs.

**Why this priority**: Bound queue pressure is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M4-03.

**Acceptance scenario**: Given sustained mixed tenants, when a tenant exceeds its quota, then its submission returns 429 and other tenants retain eligible capacity.

### Edge Cases

- Reject worker capability inflation and preserve quarantine until occupant exit.
- Missing or stale profile cannot authorize unprofiled GPU shapes. Negative slack is best effort.
- A locked or incompatible prefix must not hide eligible jobs indefinitely.

## Requirements

**Scope**: Match ready jobs to approved worker resources, then compare FIFO and deadline policies without weakening fairness or correctness.  
**Dependencies**: M3.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M4-01**: As an operator I can submit distinct CPU and GPU model jobs and observe execution only on compatible approved devices.
- **FR-M4-02**: A scientist MUST be able to use a soft deadline and observe profile-based decisions.
- **FR-M4-03**: As an operator I can enforce tenant quotas and avoid starving aged eligible jobs.

### Non-functional Requirements

- **NFR-M4-01**: Reject worker capability inflation and preserve quarantine until occupant exit.
- **NFR-M4-02**: Missing or stale profile cannot authorize unprofiled GPU shapes. Negative slack is best effort.
- **NFR-M4-03**: A locked or incompatible prefix must not hide eligible jobs indefinitely.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
