# Validation Quickstart: Performance benchmarking and reliability validation

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m9` against a fresh test database. Capture each expected observation below.

### TEST-M9-01 — Run reproducible load comparisons

Given pinned seeds and equal resources, when FIFO, EDF and least slack runs finish, then the report compares on-time success and tail wait with uncertainty.

Negative case: Include rejected, timed out, failed and unfinished jobs in outcome accounting. Avoid coordinated omission.

Evidence: Retain manifests, raw runs and a report showing baseline and policy deltas.

### TEST-M9-02 — Run the fault matrix

Given the W4 fault points, when a trial completes, then every acknowledged ID exists and has at most one published result.

Negative case: Restart reaper, expire leases during lock contention and replay lost responses. Record unresolved outcome separately from known abort. In workload W4, retain the WAL and table/index growth measurements for renewal auditing specified in the [benchmark design](../../docs/performance/verification.md).

Evidence: Retain per-fault replay seed, trace and invariant checks.

### TEST-M9-03 — Publish resource and cost evidence

Given measured workload and declared rates, when report generation runs, then every throughput and cost claim is tied to raw device time and success counts.

Negative case: Simulated GPU runs are labeled separately. Missing GPU hardware leaves certification pending.

Evidence: Retain reports with hardware manifest, runtime budget and data checks.
