# Validation Quickstart: Kubernetes deployment and scaling

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m7` against a fresh test database. Capture each expected observation below.

### TEST-M7-01 — Deploy the CPU reference

Given a fresh cluster and the CPU deployment, when migrations and workloads become ready, then a submitted job succeeds and persists across API restart.

Negative case: Bad migrations or missing artifact backend prevent readiness. Do not delete PVC on rollout.

Evidence: Retain rendered manifests, rollout output and restart evidence.

### TEST-M7-02 — Scale and drain supervisors

Given four CPU workers, when a busy worker is drained or killed, then no new claim is accepted by that worker and work completes or becomes retryable.

Negative case: API replicas require shared storage. Autoscaling optional after queue metrics and DB headroom evidence.

Evidence: Retain scale/drain traces and object reads from alternating replicas.

### TEST-M7-03 — Validate device and backup boundaries

Given a certified GPU node or CPU-only restore test, when an old worker restarts or storage restores, then stale authority is rejected and referenced objects verify.

Negative case: GPU test is conditional on hardware; shared storage subject to provider approval.

Evidence: Retain resource allocation, restore evidence and unsupported profile notes.
