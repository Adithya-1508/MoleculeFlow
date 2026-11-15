# Validation Quickstart: Scientific model integration

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m6` against a fresh test database. Capture each expected observation below.

### TEST-M6-01 — Inspect reproducibility

Given two pinned mock runs, when I read result manifests, then output bytes match and run-specific provenance identifies each execution.

Negative case: A changed weight, config or input digest changes execution identity.

Evidence: Retain known-answer fixture, provenance payload and digest-change cases.

### TEST-M6-02 — Integrate a pinned Boltz adapter

Given approved hardware and a pinned model/checkpoint, when a public fixture runs, then parsed structure identifiers, finite coordinates and expected confidence fields pass validation.

Negative case: No arbitrary paths or pickle from user. Do not send sequences to remote MSA. Keep affinity opt-in and separately validated.

Evidence: Retain fixture license, hashes, validation and hardware manifest.

### TEST-M6-03 — Certify resource and repeatability envelopes

Given a target device and bounded fixtures, when cold and warm repeats run, then runtime and peak VRAM measurements support explicit acceptance limits.

Negative case: Unsupported or OOM profile remains disabled. A CPU-only machine runs contract and fixture tests and marks GPU evidence pending.

Evidence: Retain runtime/VRAM samples and approved tolerance or pending certification.
