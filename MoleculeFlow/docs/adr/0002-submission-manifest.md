# ADR 0002 — Immutable submission manifest

Status: accepted by the owner for T101 on 2026-11-18.

## Context

`POST /v1/jobs` returns a required `Job.manifest_sha256` before a worker can
claim the job. The durable submission record must bind the approved inputs and
effective settings while retaining independent idempotency and execution identities.

## Decision

`Job.manifest_sha256` is the lowercase hexadecimal SHA-256 of the UTF-8 RFC 8785
serialization of [SubmissionManifestV1](../../contracts/schemas/submission-manifest-v1.schema.json).
The top-level field set is closed. `schema_version` is the integer `1`. Include
the resolved model version UUID, model and adapter digests, pinned configuration
schema ID, ordered verified input references, validated configuration, seed,
effective runtime, resource requirements, priority and an optional deadline.
Include `deadline_at` only when supplied. UUIDs use lowercase hyphenated form.
Normalize deadlines to UTC with uppercase `T` and `Z`, omitting a zero fractional
second and trimming trailing fractional zeros. Preserve the input array order,
including repeated references. Integers use their schema bounds. Apply RFC 8785
number and Unicode rules to normalized configuration values and reject duplicate
JSON keys, invalid Unicode and unsupported numbers before hashing.

Job IDs, idempotency keys, credentials, storage locations, mutable state and
lifecycle timestamps are outside the manifest. Persist the canonical bytes,
version and digest in the job transaction with input references, the submission
key and the initial `JOB_ACCEPTED` event for the `QUEUED` job. Job state changes
leave those bytes and digest immutable.

The submission key hashes the RFC 8785 serialization of the effective
`JobSubmit` fields using the original model and default policy. Ordered inputs
bind both artifact ID and digest. Replay resolves the key before mutable
catalog, input eligibility and quota checks. The request hash and submission
manifest hash have distinct preimages. `ClaimGrant.manifest_sha256` continues
to identify the canonical `ExecutionManifest`. Future claim processing derives
immutable provenance from the submission manifest and resolves claim-specific
fields under its own contract. The result-manifest hash identifies `ResultManifest`.

## Alternatives

Reusing the request hash would omit resolved model provenance and resources.
Using the worker execution manifest at submission would require assigning its
execution-specific fields before claim. Deferring the digest would remove a
required response field. A versioned submission manifest preserves the wire
shape and records the facts known when the job is accepted.

## Consequences

Clients receive the existing `Job` shape. The internal manifest schema is a
contract component and introduces no new request or response fields. The pinned
[`rfc8785`](https://github.com/trailofbits/rfc8785.py) implementation has no
transitive dependencies and provides ECMAScript number formatting and UTF-16
property ordering from [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785).

## Revisit and migration

Migration 001 adds the lifecycle relations and the immutable submission fields.
Migration 000 stays byte-identical. Fresh databases and validated version 000
databases can advance. A failed 001 transaction leaves version 000 available
for retry. Restoring the version 000 build requires restoring its matching
database snapshot and operator reconciliation of any jobs acknowledged after
that snapshot. A future manifest version requires explicit compatibility review
and continued replay support for persisted versions.
