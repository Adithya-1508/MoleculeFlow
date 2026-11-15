# Validation Quickstart: Dynamic batching and inference optimization

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m5` against a fresh test database. Capture each expected observation below.

### TEST-M5-01 — Run compatible work together

Given eight compatible mock jobs, when an eligible worker claims a cohort, then every item receives its own fence and exact output bytes.

Negative case: Reject incompatible tenants, versions, precision, shape, invalid size or missing profile.

Evidence: Retain batch equivalence and compatibility test reports.

### TEST-M5-02 — Cancel one member

Given a three-item cohort, when the middle job is cancelled, then its result is rejected and the other jobs may succeed.

Negative case: Missing, duplicated or reordered adapter item IDs must never publish under another job.

Evidence: Retain forced cancellation and invalid adapter-output traces.

### TEST-M5-03 — Evaluate optimization

Given identical arrivals and resource bounds, when each policy runs, then metrics quantify successful items per worker-second and queue delay.

Negative case: Overloaded or infeasible deadline anchor runs alone. Boltz stays batch size one.

Evidence: Retain batch timeline, per-policy report and activation decision.
