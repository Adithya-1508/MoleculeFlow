# Feature Specification: Durable job lifecycle

**Feature Branch**: `002-job-lifecycle`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M1.

## User Scenarios & Testing

### User Story 1 — Submit a durable job (Priority: P1)

As a scientist I receive a stable job ID that survives response loss and restart.

**Why this priority**: Submit a durable job is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M1-01.

**Acceptance scenario**: Given a valid model and uploaded input, when I submit twice with the same key and body, then one queued job exists and both responses identify it.
### User Story 2 — Upload and retrieve tenant inputs (Priority: P2)

As a scientist I can upload bounded inputs and read verified bytes within their tenant.

**Why this priority**: Upload and retrieve tenant inputs is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M1-02.

**Acceptance scenario**: Given malformed, oversized or unauthorized input, when I attempt upload or retrieval, then the API rejects it and no job can reference it.
### User Story 3 — Query and cancel work (Priority: P3)

As a scientist I can list, inspect and cancel their job.

**Why this priority**: Query and cancel work is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M1-03.

**Acceptance scenario**: Given a queued job, when I cancel twice, then the state stays CANCELLED and there is one cancellation event.

### Edge Cases

- Same key with different normalized body fails. Concurrent submits cannot exceed quota.
- Enforce streamed bytes independently of Content-Length, verify SHA-256 and prevent traversal.
- Stable pagination and generic not-found for cross-tenant IDs.

## Requirements

**Scope**: Accept and query a durable job and cancel queued work under authenticated tenant identity.  
**Dependencies**: M0.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M1-01**: A scientist MUST receive a stable job ID that survives response loss and restart.
- **FR-M1-02**: A scientist MUST be able to upload bounded inputs and read verified bytes within their tenant.
- **FR-M1-03**: A scientist MUST be able to list, inspect and cancel their job.

### Non-functional Requirements

- **NFR-M1-01**: Same key with different normalized body fails. Concurrent submits cannot exceed quota.
- **NFR-M1-02**: Enforce streamed bytes independently of Content-Length, verify SHA-256 and prevent traversal.
- **NFR-M1-03**: Stable pagination and generic not-found for cross-tenant IDs.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
