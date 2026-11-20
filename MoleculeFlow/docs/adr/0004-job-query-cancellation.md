# ADR 0004 — Job query, queued cancellation and model discovery

Status: approved by the owner for T103 on 2026-11-20.

## Job query

Return Job metadata and the immutable submission digest from PostgreSQL.
Use descending `(created_at, job_id)` keyset pagination and fetch one extra
row to detect continuation. Reuse the existing tenant index for unfiltered
pages and use a tenant-and-state index for filtered pages. The filtered
index avoids scanning unrelated terminal jobs when the selected state is rare.

Use Fernet from pinned [pyca/cryptography](https://cryptography.io/en/latest/fernet/)
for opaque authenticated and encrypted cursors. The versioned payload binds
the endpoint, tenant, exact state filter including omission, last timestamp
at PostgreSQL precision, last job ID, and original 24-hour expiration. Page
size can change. Every API replica receives the same dedicated operator key
across restarts. A key change invalidates existing cursors. Invalid input,
expired cursors and changed filters or tenants return `400 INVALID_CURSOR`.
Missing or invalid key configuration makes job listing unavailable.

A walk has no cross-request snapshot. New jobs ahead of the anchor appear
on a new walk. A job that commits behind the anchor can appear on a later
page. A cancellation keeps its position and can change filter membership.
Fernet avoids exposing the cursor anchor in plaintext and avoids persisting
server-side cursor records.

## Queued cancellation

Take the shared migration transaction lock before locking the active tenant.
The cancellation routine takes this lock itself so direct submission-role
calls also respect migration coordination. If the exclusive migration lock
is held, the routine fails immediately with SQLSTATE `55P03`. HTTP maps that
failure to `503 STORAGE_UNAVAILABLE`. After the tenant row, take the global
admission lock, then lock and recheck the job. Sample PostgreSQL wall time
after locking.
Synchronously commit the CANCELLED state, fence advance, terminal and
updated timestamps, next `JOB_CANCELLED` event and key expiry together.
Set expiry to the greater of its current value and terminal time plus
24 hours. Replays preserve the original result, expiry and event.

Record `TENANT_CANCELLED` and the authenticated tenant UUID in the audit.
Validate the required free text and discard it. Cancellation releases active
job quota after commit and retains verified inputs and artifact accounting.
Existing keys remain replayable while their rows exist. Destructive retention
is deferred. QUEUED cancellation creates no attempt or worker cleanup.
States other than QUEUED and CANCELLED return 409. Give only the submission
role the new guarded execute grant.

## Model discovery

The M1 quickstart requires authenticated `GET /v1/models`. List enabled
models for active tenants in model identifier and UUID order. Read identity,
hashes, resources, config schema, runtime and status from authoritative
columns. Require operator-supplied `name`, `version`, `license_id`,
`supports_batch` and `max_batch_size` in `models.manifest`.
Validate enabled entries against canonical `ModelVersion`. A malformed
entry returns a sanitized dependency error and requires operator correction.
Disabling a model preserves exact submission replay.

## Migration and rollback

Migration 003 adds the filtered index, guarded routine and grants. The migrator validates
the 002 prefix and checks the new catalog and privilege state inside the
migration transaction. Migrations 000–002 retain their accepted checksums.
The validator requires the exact owner-issued function ACL for the owner
and submission role, with no grant option on submission. It checks login
roles that can inherit execution authority or assume a role with that
authority. The trusted function owner and PostgreSQL superusers retain
their existing administrative authority. Readiness, runtime validation and
migration reruns reject drift. The validator leaves operator-managed grants
and memberships in place for explicit correction.

To roll back a deployed build, stop traffic, restore a matching 002 database
and artifact snapshot, then reconcile acknowledgments since the snapshot.
