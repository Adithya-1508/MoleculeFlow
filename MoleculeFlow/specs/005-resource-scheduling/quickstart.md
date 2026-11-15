# Validation Quickstart: Resource-aware scheduling

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m4` against a fresh test database. Capture each expected observation below.

### TEST-M4-01 — Respect physical placement

Given a GPU job and CPU worker, when the worker polls, then it receives no incompatible assignment and a compatible worker can later claim.

Negative case: Reject worker capability inflation and preserve quarantine until occupant exit.

Evidence: Retain mixed-pool grant trace and oversubscription rejection.

### TEST-M4-02 — Compare deadline policies

Given equal-capacity workers and held-out workload, when FIFO, EDF and least slack are replayed, then rankings follow declared policy and misses are counted.

Negative case: Missing or stale profile cannot authorize unprofiled GPU shapes. Negative slack is best effort.

Evidence: Retain deterministic decisions and calibration histogram.

### TEST-M4-03 — Bound queue pressure

Given sustained mixed tenants, when a tenant exceeds its quota, then its submission returns 429 and other tenants retain eligible capacity.

Negative case: A locked or incompatible prefix must not hide eligible jobs indefinitely.

Evidence: Retain quota race and held-out fairness results.
