# Feature Specification: Fault tolerance and recovery

**Feature Branch**: `004-recovery`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M3.

## User Scenarios & Testing

### User Story 1 — Recover abandoned attempts (Priority: P1)

As an operator I can restart a worker or the reaper and recover leased work.

**Why this priority**: Recover abandoned attempts is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M3-01.

**Acceptance scenario**: Given an expired lease and healthy DB, when a reaper runs, then the expired attempt is closed and the job waits for retry or fails with an explicit reason.
### User Story 2 — Exhaust retries and cancel (Priority: P2)

As a scientist I see a final explanation when a retryable job runs out of attempts or is cancelled.

**Why this priority**: Exhaust retries and cancel is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M3-02.

**Acceptance scenario**: Given a retry-wait job, when cancellation wins before a claim, then the job stays CANCELLED and no new grant is issued.
### User Story 3 — Recover artifact crash windows (Priority: P3)

As an operator I can reclaim orphaned output without deleting a published result.

**Why this priority**: Recover artifact crash windows is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M3-03.

**Acceptance scenario**: Given a candidate contested by commit and GC, when either wins its lock first, then a published result has readable bytes or commit rejects the tombstone.

### Edge Cases

- Force both lock orders. A committed unexpired renewal writes one ordered LEASE_RENEWED, and the reaper rechecks the resulting expiry. When expiry wins, the stale grant cannot revive itself or emit LEASE_RENEWED.
- Separate transient DB/API errors from model validation and device OOM. Never requeue terminal jobs.
- Repeated deletion, lost put response and DB outage must converge without exposing partial output.

## Requirements

**Scope**: Recover expired work, bound retries, and handle partial failures without invalid publication.  
**Dependencies**: M2.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M3-01**: As an operator I can restart a worker or the reaper and recover leased work.
- **FR-M3-02**: A scientist I see a final explanation when a retryable job runs out of attempts or is cancelled.
- **FR-M3-03**: As an operator I can reclaim orphaned output without deleting a published result.

### Non-functional Requirements

- **NFR-M3-01**: Force both lock orders. A committed unexpired renewal writes one ordered LEASE_RENEWED, and the reaper rechecks the resulting expiry. When expiry wins, the stale grant cannot revive itself or emit LEASE_RENEWED.
- **NFR-M3-02**: Separate transient DB/API errors from model validation and device OOM. Never requeue terminal jobs.
- **NFR-M3-03**: Repeated deletion, lost put response and DB outage must converge without exposing partial output.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
