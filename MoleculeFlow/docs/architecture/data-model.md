# Canonical data model

Use UUID primary keys, UTC timestamptz, immutable content digests and bounded typed metadata. Every client-owned relationship is tenant scoped. Persist model and input digests at submission. DB row checks and unique constraints complement transition guards.

| Relation | Identity and fields | Constraints and indexes |
|---|---|---|
| tenants | id, active, admission limits | Serialize submit quota checks with tenant row lock. |
| models | model_id, immutable version_digest, adapter_id, manifest, enabled | Unique model and digest. Disabling blocks new admissions. Existing jobs keep their version. |
| artifacts | id, tenant_id, purpose, sha256, bytes, media_type, storage_key, object_version, attempt_id, state, timestamps | Unique storage identity. Owner/attempt association immutable. Index cleanup state and creation time. |
| input_uploads | artifact_id, tenant_id, endpoint_major, key, writer_deadline, superseded_at, tombstoned_at, reclaimed_at | One writer per artifact identity and one current receipt per tenant, endpoint and key. The artifact size accounts for maximum bytes until durable finalization or reclamation. |
| jobs | id, tenant_id, model digest, canonical submission manifest bytes, manifest schema version and digest, state, priority, deadline_at, available_at, fence, current attempt, limits, created_at, terminal_at | Immutable submission manifest per [ADR 0002](../adr/0002-submission-manifest.md). State enum, nonnegative fence. Partial eligibility index on queued/retry status, available_at and priority. Stable listing index tenant, created_at, id. |
| job_inputs | job_id, tenant_id, ordinal, artifact_id | Composite tenant FK to job and artifact. Unique ordinal. |
| submission_keys | tenant_id, key, request_hash, job_id, expiry | Unique tenant+key. Retain until terminal plus 24 hours and at least 24 hours from submit. |
| worker_sessions | worker_id, session_id, epoch, boot_id, registered profile, last_seen, capacity state | Latest epoch for approved device identity. Unique worker and boot. |
| claim_receipts | worker session, request_id, immutable grant list, disposition timestamps | Unique session and request. Track through active leases plus 24 hours. |
| attempts | id, job_id, attempt_no, fence, worker session, lease_until, started_at, execution_limit_at, outcome, error_code | Unique job+fence and job+attempt_no. Partial expiry index for live attempts. |
| results | job_id, tenant_id, attempt_id, manifest hash, committed_at | Job PK enforces one result. Foreign keys to winning attempt and tenant job. |
| result_items | result job_id, artifact_id, ordinal | Unique result ordinal. Verified immutable candidate only. |
| events | id, job_id, event_seq, type, occurred_at, attempt_id, reason, safe metadata | Unique job+sequence and event ID. Appended in the mutation transaction. LEASE_RENEWED carries the current attempt, fence and committed expiry. |
| execution_profiles | profile_digest, model digest, device class, shape bucket, runtime digest, sample and envelope metadata | Immutable revisions, approval and calibration bounds. |

The [transition protocol](../reliability/protocol.md) owns mutations. Physical slot state is tracked separately from job state. Deleting a staged artifact first locks and marks its DB record, and a publication must lock and verify it is still eligible. Restores rebuild consistency checks before readiness. Table and index changes require an expand/contract migration and a checked rollback path.

## Isolation and retention

At claim, bind the worker principal and session to an approved physical slot, generation and allowed tenant pool. The slot persists through worker boot replacement. A cohort can contain multiple job attempts with separate fences under the same slot generation. Track confirmed cleanup before releasing the slot.

Each input or candidate has a reservation, a verification state, and a deletion state. An upload reservation constrains owner, size and writer deadline. References pin the exact bytes or object version. Retention protects all result and job-input references until the corresponding metadata retention operation removes the reference. A retention operation that deletes job history is a separate owner policy, with explicit audit and replay implications.
