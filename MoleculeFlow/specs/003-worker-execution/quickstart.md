# Validation Quickstart: Distributed worker execution

Run `bash scripts/verify_postgres.sh -m m2` from the project directory on
native Linux or WSL2. It starts the pinned CPU-only PostgreSQL Compose profile,
provisions disposable database credentials and runs the applicable worker tests.

### TEST-M2-01 — Register and claim

Given two workers polling a single queued job, when they race, then exactly one live grant exists.

Verify receipt and manifest identity after API and PostgreSQL restart, including
an empty receipt. Verify rejection for replaced epochs, wrong worker or slot,
unauthorized tenant-pool access and exhausted counters. Hold one queued job
lock to show that another eligible job can be selected. Inject a SQL failure
after the transition and receipt writes, then read back the job, attempt, slot,
receipt and audit state.

Evidence: Retain two-process claims, replay and epoch rejection transcripts
with the PostgreSQL readbacks.

### TEST-M2-02 — Execute deterministic mock

Given equal canonical inputs and settings, when jobs run on different mock workers, then output bytes match and manifests identify both runs.

Bound child output and runtime, propagate cancel and record process cleanup. On real PostgreSQL, observe the new lease and exactly one matching LEASE_RENEWED after commit. Force an event insert failure after expiry update, then verify neither change committed. Reject stale attempts, sessions/epochs, slot generations or fences and expired leases using post-lock DB time. Verify rejected calls produce no successful renewal event.

Retry after a lost success response. Each accepted transaction has a distinct event ID and increasing job sequence, even at the same deadline cap. Duplicate reads of one event deduplicate by ID. Verify reaper interleavings in [TEST-M3-01](../004-recovery/quickstart.md#test-m3-01--recover-abandoned-attempts).

Evidence: Retain canonical output hash, fixture manifest, cancellation cleanup logs and PostgreSQL renewal/audit traces.

### TEST-M2-03 — Publish verified results

Given an accepted commit with a lost response, when the same attempt replays the manifest, then it receives the published result and there is one result record.

Negative case: Reject stale fences, incorrect candidate owner, inconsistent digest and cancel-first race.

Evidence: Retain forced commit/cancel orderings and checksum verification report.
