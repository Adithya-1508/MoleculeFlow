# Validation Quickstart: Distributed worker execution

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m2` against a fresh test database. Capture each expected observation below.

### TEST-M2-01 — Register and claim

Given two workers polling a single queued job, when they race, then exactly one live grant exists.

Negative case: Replay a lost claim response without assigning new work. A replaced boot cannot mutate current jobs.

Evidence: Retain two-process claims, replay and epoch rejection transcripts.

### TEST-M2-02 — Execute deterministic mock

Given equal canonical inputs and settings, when jobs run on different mock workers, then output bytes match and manifests identify both runs.

Bound child output and runtime, propagate cancel and record process cleanup. On real PostgreSQL, observe the new lease and exactly one matching LEASE_RENEWED after commit. Force an event insert failure after expiry update, then verify neither change committed. Reject stale attempts, sessions/epochs, slot generations or fences and expired leases using post-lock DB time. Verify rejected calls produce no successful renewal event.

Retry after a lost success response. Each accepted transaction has a distinct event ID and increasing job sequence, even at the same deadline cap. Duplicate reads of one event deduplicate by ID. Verify reaper interleavings in [TEST-M3-01](../004-recovery/quickstart.md#test-m3-01--recover-abandoned-attempts).

Evidence: Retain canonical output hash, fixture manifest, cancellation cleanup logs and PostgreSQL renewal/audit traces.

### TEST-M2-03 — Publish verified results

Given an accepted commit with a lost response, when the same attempt replays the manifest, then it receives the published result and there is one result record.

Negative case: Reject stale fences, incorrect candidate owner, inconsistent digest and cancel-first race.

Evidence: Retain forced commit/cancel orderings and checksum verification report.
