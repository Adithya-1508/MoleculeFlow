# Feature Specification: Distributed worker execution

**Feature Branch**: `003-worker-execution`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M2.

## User Scenarios & Testing

### User Story 1 — Register and claim (Priority: P1)

As a worker I can obtain a durable grant bound to my current session and available slot.

**Why this priority**: Register and claim is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M2-01.

**Acceptance scenario**: Given two workers polling a single queued job, when they race, then exactly one live grant exists.
### User Story 2 — Execute deterministic mock (Priority: P2)

As an operator I can run two CPU workers and reproduce output from a pinned fixture.

**Why this priority**: Execute deterministic mock is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M2-02.

**Acceptance scenario**: Given equal canonical inputs and settings, when jobs run on different mock workers, then output bytes match and manifests identify both runs.
### User Story 3 — Publish verified results (Priority: P3)

As a scientist I can read one result after the winning attempt completes.

**Why this priority**: Publish verified results is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M2-03.

**Acceptance scenario**: Given an accepted commit with a lost response, when the same attempt replays the manifest, then it receives the published result and there is one result record.

### Edge Cases

- Replay a lost claim response without assigning new work. A replaced boot cannot mutate current jobs.
- Bound child output and runtime, propagate cancel and record process cleanup. Every accepted renewal commits the lease and its ordered LEASE_RENEWED event atomically. Reject stale or expired authority without emitting the event.
- Reject stale fences, incorrect candidate owner, inconsistent digest and cancel-first race.

## Requirements

**Scope**: Execute CPU mock work in isolated processes with fenced result publication.  
**Dependencies**: M1.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M2-01**: A worker MUST be able to obtain a durable grant bound to my current session and available slot.
- **FR-M2-02**: As an operator I can run two CPU workers and reproduce output from a pinned fixture.
- **FR-M2-03**: A scientist MUST be able to read one result after the winning attempt completes.

### Non-functional Requirements

- **NFR-M2-01**: Replay a lost claim response without assigning new work. A replaced boot cannot mutate current jobs.
- **NFR-M2-02**: Bound child output and runtime, propagate cancel and record process cleanup. Every accepted renewal commits the lease and its ordered LEASE_RENEWED event atomically. Reject stale or expired authority without emitting the event.
- **NFR-M2-03**: Reject stale fences, incorrect candidate owner, inconsistent digest and cancel-first race.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
