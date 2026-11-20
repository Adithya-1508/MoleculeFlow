# Lifecycle event and durable delivery contract

M1 queued cancellation records `JOB_CANCELLED` with reason code
`TENANT_CANCELLED` and the authenticated tenant UUID in internal
`actor_tenant_id` metadata. The API discards the supplied free text after
validation. Replaying cancellation preserves the original event and
timestamp. See [ADR 0004](../docs/adr/0004-job-query-cancellation.md).

MoleculeFlow v1 has no external message broker, Redis stream, or queue acknowledgment API. PostgreSQL job eligibility and claim transactions constitute the durable work queue. [ClaimGrant](schemas/claim-grant.schema.json) is the delivery envelope. Returning a grant follows the same committed transaction that creates its attempt and reserves capacity. Receiving it is not an acknowledgment that inference succeeded. Lease expiry and reaper rules recover abandoned authority. Polling hints and telemetry are never required for work discovery.

Each authoritative lifecycle mutation, including a renewal that leaves the job RUNNING, appends an immutable [ExecutionEvent](schemas/execution-event.schema.json). Sequence increases per job under the job lock, is unique with job_id, and defines authoritative ordering; wall-clock timestamps are diagnostic. Event records contain no raw inputs, bearer tokens or signed object URLs. Typed reason codes accompany failure/cancellation; detailed diagnostic logs correlate by event/job/attempt IDs with redaction and access controls. Per-event IDs are UUIDs. Event insertion failure rolls back the associated lifecycle change.

Required types: JOB_ACCEPTED, ATTEMPT_CLAIMED, LEASE_RENEWED, LEASE_EXPIRED, ATTEMPT_FAILED, RETRY_ELIGIBLE, JOB_CANCELLED, RESULT_COMMITTED, JOB_FAILED. Each committed renewal appends exactly one LEASE_RENEWED with the current attempt ID, fence and resulting lease expiry. The event and expiry update commit together. A rejected renewal appends no LEASE_RENEWED. Telemetry may supplement these durable records. A single transaction may append multiple ordered lifecycle events, such as LEASE_EXPIRED followed by JOB_FAILED after retry exhaustion. Terminal event and terminal row agree.

Renew has no request idempotency key. A retry after an ambiguous response is a new guarded renewal. If accepted, it has its own event ID and next job sequence, including when the deadline cap returns the same expiry. Consumers deduplicate repeated reads by event ID and order by the numeric sequence within each job. A repeated event ID or job sequence with different contents is an integrity error.

No external subscriber delivery guarantee is provided in v1. Metrics/log/trace export may be lossy without compromising correctness. If future webhooks or a broker require durable delivery, add a separately specified transactional outbox with unique event IDs, at-least-once replay, consumer deduplication, retention and reconciliation. Never let an external queue acknowledgment grant execution authority or bypass job fencing.
