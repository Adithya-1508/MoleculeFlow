# Validation Quickstart: Observability and operational tooling

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m8` against a fresh test database. Capture each expected observation below.

### TEST-M8-01 — Correlate a recovered job

Given a job with a failed first attempt, when I inspect its ID, then logs, trace links and audit events show both attempts and their outcomes.

Negative case: Trace sampling and collector outage cannot remove the durable audit trail or block transitions.

Evidence: Retain trace screenshot or export, event sequence and exporter-off run.

### TEST-M8-02 — Measure capacity and queue health

Given a mixed CPU workload, when metrics scrape, then counters reconcile with completed attempts and latency histograms capture slow cases.

Negative case: No job IDs, tenant IDs, raw model inputs or unbounded error text in labels.

Evidence: Retain scrape fixture, label cardinality test and event reconciliation counts.

### TEST-M8-03 — Diagnose a degraded deployment

Given a stopped reaper or DB outage, when the system degrades, then alert evidence distinguishes the condition and the runbook describes recovery.

Negative case: Liveness stays process-local. Readiness and alerting distinguish DB, migrations and artifact availability.

Evidence: Retain alert timeline and tested runbook outcomes.
