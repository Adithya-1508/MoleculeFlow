# Validation Quickstart: Security hardening and release readiness

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m10` against a fresh test database. Capture each expected observation below.

### TEST-M10-01 — Enforce tenant and worker boundaries

Given a tenant token and guessed artifact, job or internal worker ID, when the client reads or mutates it, then access is denied and no data is exposed.

Negative case: Exercise token rotation, expired epochs, upload traversal, oversized inputs and malformed model payloads.

Evidence: Retain negative authorization and redaction results plus credential rotation trace.

### TEST-M10-02 — Restore and reject stale traffic

Given a restore with an old active grant, when the old worker tries to renew or publish, then its credential is rejected and verified artifacts remain readable.

Negative case: Test corrupt/missing backup object, old fence values and partially restored storage.

Evidence: Retain restore timings, missing-object gate and old-session rejection evidence.

### TEST-M10-03 — Assemble release evidence

Given a pinned candidate, when CI produces artifacts, then operator documentation lists component digests, risks, tested profiles and unresolved owner decisions.

Negative case: Block public release on unresolved critical/high release findings or unapproved data/storage/security boundaries.

Evidence: Retain signed or digest-pinned candidate metadata and release checklist.
