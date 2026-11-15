# Validation Quickstart: Fault tolerance and recovery

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m3` against a fresh test database. Capture each expected observation below.

### TEST-M3-01 — Recover abandoned attempts

Given an expired lease and healthy DB, when a reaper runs, then the expired attempt is closed and the job waits for retry or fails with an explicit reason.

Negative case: Force both lock orders. A committed unexpired renewal writes one ordered LEASE_RENEWED, and the reaper rechecks the resulting expiry. When expiry wins, the stale grant cannot revive itself or emit LEASE_RENEWED.

Evidence: Retain kill/restart timestamps and both renewal/reaper race traces with ordered event rows.

### TEST-M3-02 — Exhaust retries and cancel

Given a retry-wait job, when cancellation wins before a claim, then the job stays CANCELLED and no new grant is issued.

Negative case: Separate transient DB/API errors from model validation and device OOM. Never requeue terminal jobs.

Evidence: Retain seeded property runs, retry schedule trace and exhaustion evidence.

### TEST-M3-03 — Recover artifact crash windows

Given a candidate contested by commit and GC, when either wins its lock first, then a published result has readable bytes or commit rejects the tombstone.

Negative case: Repeated deletion, lost put response and DB outage must converge without exposing partial output.

Evidence: Retain fault traces for crash before upload, after upload, after commit and during deletion.

Use the [fault matrix](../../docs/reliability/fault-matrix.md) to force both sides of each race. Capture the primary database state and event sequence after the tested operation finishes. Hold the output artifact lock past the attempt deadline to verify publication checks time after all locks. During restore tests, maintain the old worker grant and credential so replay tests exercise the real rollback boundary.
