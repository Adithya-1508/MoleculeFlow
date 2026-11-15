# Tasks: Observability and operational tooling

**Input**: [spec](spec.md), [plan](plan.md), [research](research.md), [entities](data-model.md), [contracts](contracts/README.md).

## Phase 1: Setup

Confirm predecessor evidence and establish isolated test DB and CPU profile.

## Phase 2: Foundational

Review endpoint scope, invariants and acceptance fixtures. Add failing acceptance tests before enabling behavior.

## Phase 3: User Story 1

- [ ] T801 [US1] Correlate a recovered job in src/moleculeflow/telemetry/tracing.py, src/moleculeflow/worker/supervisor.py. Prerequisites: M3 and reviewed feature contracts. Store validated trace context on attempts or link from execution events. Instrument database, scheduler and upload phases. Use nonblocking bounded exporter.
  - Acceptance: Given a job with a failed first attempt, when I inspect its ID, then logs, trace links and audit events show both attempts and their outcomes.
  - Required test: TEST-M8-01. Trace sampling and collector outage cannot remove the durable audit trail or block transitions.
  - Completion evidence: Retain trace screenshot or export, event sequence and exporter-off run.
## Phase 4: User Story 2

- [ ] T802 [US2] Measure capacity and queue health in src/moleculeflow/telemetry/metrics.py, deploy/observability/prometheus.yaml. Prerequisites: M3 and T801. Expose private metrics with stable bounded labels. Add gauges for ready age, pool wait and quarantined slots plus histograms for stage timing.
  - Acceptance: Given a mixed CPU workload, when metrics scrape, then counters reconcile with completed attempts and latency histograms capture slow cases.
  - Required test: TEST-M8-02. No job IDs, tenant IDs, raw model inputs or unbounded error text in labels.
  - Completion evidence: Retain scrape fixture, label cardinality test and event reconciliation counts.
## Phase 5: User Story 3

- [ ] T803 [US3] Diagnose a degraded deployment in deploy/observability/alerts.yaml, docs/operations/runbook.md, tests/fault/test_alerts.py. Prerequisites: M3 and T802. Alert on overdue sweep, old eligible job, rising lease loss, integrity failure and exporter drop. Test readiness and alert transition timing.
  - Acceptance: Given a stopped reaper or DB outage, when the system degrades, then alert evidence distinguishes the condition and the runbook describes recovery.
  - Required test: TEST-M8-03. Liveness stays process-local. Readiness and alerting distinguish DB, migrations and artifact availability.
  - Completion evidence: Retain alert timeline and tested runbook outcomes.

## Final Phase: Polish and verification

Run [quickstart](quickstart.md), update evidence references and record constitution gate review.

## Dependencies & Execution Order

Implement in checklist order because the journeys share setup and state. Independent test fixtures may be authored in parallel once interfaces are frozen. Stop after this milestone passes its gates.

