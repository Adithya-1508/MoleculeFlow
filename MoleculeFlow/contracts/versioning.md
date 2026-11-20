# Versioning, defaults, and compatibility

`/v1` is the public and internal contract major version. The planning document version0.1.0 is not a deployed API release. An incompatible field removal/type change, new required field, meaning change or previously valid input rejection requires a new major API or explicit pre-release migration approval. Adding optional response fields also requires testing older clients: schemas reject unknown fields by default, so do not assume every additive change is safe. Code-generated clients must document whether they tolerate extra response fields. Enums are closed until negotiated. A01 approves LEASE_RENEWED in the pre-release ExecutionEvent baseline. Publish and consume it with the reconciled schema.

All timestamps are UTC RFC3339 with explicit offset, emitted with `Z`; resource units are bytes and CPU millicores. IDs are UUIDs. Fences, epochs and event sequences are decimal strings representing nonnegative signed64 values. JSON numeric runtime/resource values remain below 2^53−1. Hashes are lowercase SHA-256 hex. RFC8785 canonicalization applies after typed validation and default resolution; reject nonfinite numbers, duplicate JSON keys and strings that cannot be represented consistently. Input arrays preserve order; outputs are canonicalized in ascending output-name order before hashing. Config schemas reject unknown fields and describe numeric bounds.

Job defaults: priority2; seed0; max_runtime_seconds resolved from the immutable model version and capped by its policy, never above86400. deadline_at is optional and soft: it guides ordering and is not cancellation or a hard real-time promise. Omitted defaults are stored in execution manifest. `deadline_at` in the past is accepted as already late unless model policy explicitly forbids it. Queue residence max24h is separate. A model disabled after submission does not invalidate an exact submission replay; a security revocation may block future execution via an explicit audited operator transition.

Submission idempotency is scoped to tenant+endpoint-major+Idempotency-Key. Keys contain1–128 visible ASCII characters. An existing key is resolved before mutable admission checks using its original defaults and model resolution. Same normalized request returns200 and original job; changed normalized request409; new key201 after commit. Retain until at least max(submitted+24h, terminal+24h). Active job keys never expire. After deletion, reusing a key may create a new job; clients must generate fresh random keys for intended new submissions. Input-upload keys have the same byte-identity rule, retained at least24h and as long as the referenced artifact is reserved/in use. Candidate keys are scoped to attempt and retained through its lifecycle plus24h.

The submission key stores the SHA-256 of canonical `JobSubmit` with effective
defaults, original model resolution and ordered input references (artifact ID
and digest). [ADR 0002](../docs/adr/0002-submission-manifest.md) defines the
different preimage for `Job.manifest_sha256`. The job digest remains immutable.
The worker grant and result contracts retain their own manifest digests.

For input uploads, the identity is the server-computed SHA-256, actual byte length
and lowercase artifact media type. The optional checksum is an assertion, including
on replay. A completed key is resolved before the new-upload media allowlist and
storage quota. Active keys return a bounded conflict. An expired writer can be
replaced with a fresh reservation without releasing its old storage accounting.
Completed keys are retained while their artifacts are retained. See
[ADR 0003](../docs/adr/0003-input-artifacts.md) for the M1 policy.

Job pagination uses stable keyset order `(created_at, job_id)` descending.
Page size is 1–200 and defaults to 50. The opaque cursor binds to the jobs
endpoint, authenticated tenant and exact state filter, including omission.
Page size may change. The encoded input cap is 2048 characters. Continuation
preserves the original 24-hour expiry. Malformed, tampered, expired,
incompatible and cross-tenant cursors return `400 INVALID_CURSOR`. A key
change invalidates outstanding cursors. Cross-tenant job identifiers return 404.

A walk reads committed data without snapshot isolation. New jobs ahead of
the anchor appear in a new walk. A job that commits behind the anchor can
appear on a later page. Cancellation keeps the sort key fixed and can change
state-filter membership. See [ADR 0004](../docs/adr/0004-job-query-cancellation.md).

Schema files under `schemas/` are JSON Schema2020-12. `schema-bundle.json` contains the shared authoritative definitions; named schema files are self-contained derived views and must be regenerated atomically when definitions change. OpenAPI component definitions must remain structurally equal to the bundle. Examples are schema fixtures, not real jobs or credentials. `examples/index.json` maps each example to its schema. Future CI checks reference resolution, example validity, duplicate operation IDs, and breaking changes against the last approved contract baseline.
