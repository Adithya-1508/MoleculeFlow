# Feature Specification: Observability and operational tooling

**Feature Branch**: `009-observability`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M8.

## User Scenarios & Testing

### User Story 1 — Correlate a recovered job (Priority: P1)

As an operator I can follow one job across submission, lost worker, retry and successful publication.

**Why this priority**: Correlate a recovered job is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M8-01.

**Acceptance scenario**: Given a job with a failed first attempt, when I inspect its ID, then logs, trace links and audit events show both attempts and their outcomes.
### User Story 2 — Measure capacity and queue health (Priority: P2)

As an operator I can see queue age, lease loss, execution time and utilization by approved resource class.

**Why this priority**: Measure capacity and queue health is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M8-02.

**Acceptance scenario**: Given a mixed CPU workload, when metrics scrape, then counters reconcile with completed attempts and latency histograms capture slow cases.
### User Story 3 — Diagnose a degraded deployment (Priority: P3)

As an operator I can choose a remediation from alert evidence.

**Why this priority**: Diagnose a degraded deployment is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M8-03.

**Acceptance scenario**: Given a stopped reaper or DB outage, when the system degrades, then alert evidence distinguishes the condition and the runbook describes recovery.

### Edge Cases

- Trace sampling and collector outage cannot remove the durable audit trail or block transitions.
- No job IDs, tenant IDs, raw model inputs or unbounded error text in labels.
- Liveness stays process-local. Readiness and alerting distinguish DB, migrations and artifact availability.

## Requirements

**Scope**: Trace a job from durable admission through worker attempts and diagnose failures without exposing sensitive inputs.  
**Dependencies**: M3.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M8-01**: As an operator I can follow one job across submission, lost worker, retry and successful publication.
- **FR-M8-02**: As an operator I can see queue age, lease loss, execution time and utilization by approved resource class.
- **FR-M8-03**: As an operator I can choose a remediation from alert evidence.

### Non-functional Requirements

- **NFR-M8-01**: Trace sampling and collector outage cannot remove the durable audit trail or block transitions.
- **NFR-M8-02**: No job IDs, tenant IDs, raw model inputs or unbounded error text in labels.
- **NFR-M8-03**: Liveness stays process-local. Readiness and alerting distinguish DB, migrations and artifact availability.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
