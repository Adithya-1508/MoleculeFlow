# MoleculeFlow contract index

These are proposed implementation contracts, not running endpoints.

- [OpenAPI3.1](openapi.yaml): tenant APIs, worker APIs, typed errors and security boundaries.
- [Shared JSON Schema2020-12 definitions](schemas/schema-bundle.json): canonical validation shapes.
- [Worker protocol](worker-protocol.md): identity, leases, replay, capacity, uploads and cleanup.
- [Adapter protocol](adapter-protocol.md): mock known-answer algorithm and molecular adapter boundary.
- [Versioning](versioning.md): defaults, canonicalization, idempotency, pagination and compatibility.
- [Submission manifest](schemas/submission-manifest-v1.schema.json): immutable internal provenance behind `Job.manifest_sha256`.
- [Events](events.md): database event log and explicit absence of an external queue.
- [Example-to-schema mapping](examples/index.json): validation fixtures.

Precedence: engineering constitution and normative correctness protocol govern semantics; OpenAPI governs wire fields; the architecture-owner must resolve contradictions before implementation. Model-specific config validation and authorization invariants are additional to JSON Schema. All limits are proposed initial bounds, not measured performance claims.
