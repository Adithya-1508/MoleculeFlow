# Worker wire protocol v1

T201 implements registration and single-job claiming. [OpenAPI](openapi.yaml) defines payloads; [normative lifecycle protocol](../docs/reliability/protocol.md) defines transaction authority. JSON Schema validation is necessary but does not establish authorization, compatibility, immutability, or lifecycle validity.

## Identity and trust

The operator provisions a physical `slot_id`, stable `worker_id`, allowed model versions, pool, resource ceilings and a distinct worker bearer credential. Workers cannot create their own authoritative GPU capacity. Registration supplies a random `boot_id`; exact repeats return the same session. A fresh boot increments a persistent worker epoch and generates a fresh session UUID. Epochs and job fencing tokens are decimal strings on the wire to prevent JavaScript precision loss; storage remains signed BIGINT bounded at 9223372036854775807. Exhaustion fails closed.

T201 checks registered model versions, reported resources and runtime digest
against operator inventory. A repeated boot with a changed profile conflicts.
An authorized exact replay of a replaced boot returns its historical session
and the current slot state. The latest session retains authority.

A worker identity is not a tenant user. Its credential may fetch only input artifacts for its active grants, upload attempt-scoped outputs, and operate its approved slot. It cannot list tenant jobs, cancel user jobs, read another worker's output or access PostgreSQL. Registration never releases an unresolved prior physical occupant. Authenticated expired sessions may replay an already-published identical result, but may not create or mutate results. Revoked credentials cannot replay.

## Claim, execute, and clean up

1. Supervisor holds its operator-assigned physical-device lock, verifies no old child process exists, and confirms the server slot is IDLE. Send a fresh claim `request_id` UUID. One slot executes one cohort; M2 supports one job, M5 supports a compatible batch.
2. Claim transaction reserves tenant and slot capacity and persists jobs, attempts, fences, leases, execution manifest and claim receipt together. Response is returned only after commit. Receipt survives all active grants and at least 24 hours afterward. Retention is a time-based sweep (default 7 days, configurable, database-enforced 24-hour floor): a receipt is swept only when every grant it carries is terminal or revoked and the retention interval has passed since that terminal instant. Sweeping replaces the receipt with a tombstone (request ID, session, disposition) kept for one further retention period; a replay against a tombstone returns TERMINAL (or the original empty result) and never assigns new work. Sessions with no live slot, no attempt provenance, and no receipt or tombstone inside retention are swept likewise; sessions that ran attempts are retained as provenance. The sweep is bounded-batch, idempotent, and serializes with claims on the slot lock.
3. If the response is lost, retry the identical request with the same session and request ID. Within the retention plus tombstone window, an old ID never assigns new work; after tombstone expiry there is no unbounded assertion of idempotency, mirroring submission-key retention. Return original grant identities and current `disposition`. ACTIVE alone permits execution; REVOKED and TERMINAL require local reconciliation/cleanup, not inference. An empty receipt remains empty; the next poll uses a fresh request ID.
4. Supervisor launches a controlled adapter child. Renew every 15 seconds against a starting 60-second lease. Heartbeat independently reports health every 15 seconds and never extends a lease. Renewal is capped at `attempt_deadline_at`; RUNNING includes loading, inference, validation and uploads. Post-lock DB time controls validity. A successful response follows the transaction that persists expiry and its [LEASE_RENEWED event](events.md).
5. Upload candidate artifacts, validate outputs, and commit a result manifest before authority expires. Every mutation carries session, epoch and current job fence; claims additionally bind slot. The API samples DB time after every needed lock. Stale authority returns 409 `STALE_LEASE` even before reaper runs.
6. Result commit stores at most one logical result set per job. Exact attempt plus canonical result-manifest digest replay returns the original result after lease expiration. A changed manifest conflicts. This exception does not authorize a new publication.
7. After failure, cancellation or successful publication, verify child termination and device cleanup. Send a cleanup attestation for the exact occupant generation. Only then can a slot be IDLE. Lease expiry quarantines it. Fencing metadata does not terminate CUDA work.

`occupant_generation` is the slot's durable monotonically increasing generation assigned at cohort reservation. It is distinct from each job fence and worker epoch; the claim response carries it. Cleanup authority is server-bound to this generation. For new-boot cleanup, the operator must approve a supervisor recovery policy or perform an operator repair; accepting arbitrary previous generations is forbidden.

T201 binds each receipt to its worker, original session and `max_jobs` value.
The same worker cannot reuse a request ID in another session. A replaced
session can retrieve its own existing receipt while its credential and
tenant-pool access remain authorized. A nonterminal grant from that session
is REVOKED. The original execution manifest is immutable and its RFC 8785
digest differs in scope from the submission digest. The M2
`batch_compatibility_key` identifies a singleton cohort by the RFC 8785
digest of the object containing only `job_id`.

## Artifact transfer and result publication

[ADR 0003](../docs/adr/0003-input-artifacts.md) governs M1 tenant input admission,
content signatures, reservation accounting and replay. Candidate upload and worker
authorization retain the separate attempt-scoped contract below.

Input uploads default to 64 MiB; candidate uploads to 256 MiB each, at most 32 outputs. Model catalogs can lower these caps. All bytes count against the tenant's 512 MiB development quota, including reserved uploads. Request JSON is bounded to 256 KiB. The application enforces cumulative stream size even when Content-Length is absent or wrong. No archive unpacking or arbitrary remote fetch is provided by this interface.

Persist a reservation before writing bytes. Default hard transfer/verification timeout is 120 seconds. Artifact backend writes a unique immutable name, computes SHA-256 over actual bytes, verifies type/size, fsyncs local bytes and directory or verifies durable object-store completion, and only then marks VERIFIED. An optional claimed SHA mismatch is 422 and never creates a verified artifact. A cancelled/expired attempt cannot finish candidate registration. Upload retries use Idempotency-Key scoped to tenant+input endpoint or attempt+candidate endpoint. Matching bytes return the original artifact; changed bytes conflict. The receiver must still drain safely or terminate the request before returning a replay.

No uploaded candidate is publicly published until commit. Commit recomputes the RFC 8785 digest of ResultManifest, verifies job and attempt IDs, each output name's uniqueness, exact checksum/media type, tenant/attempt/fence binding and VERIFIED/non-tombstoned metadata. It then inserts the result and terminal event in the job transaction. Candidate references become PUBLISHED transactionally. Verification outside the transaction is safe only because the referenced bytes are immutable. The output validator is trusted adapter code, not a user-supplied boolean.

Garbage collection tombstones metadata before deletion. It waits beyond the hard transfer lifetime plus a 24-hour retry/response grace before sweeping exact objects; inventory reconciliation finds late orphan writes. Output metadata, references and retention decisions must be locked consistently with commit. A lost object after successful publication is an integrity incident, never silent re-execution.

## Failure and retry semantics

| Worker code | Server action |
|---|---|
| INFRASTRUCTURE_TRANSIENT, WORKER_SHUTDOWN | Retry within budget; quarantine until cleanup confirmed |
| INPUT_INVALID, INPUT_CORRUPT, ADAPTER_ERROR, OUTPUT_INVALID | Terminal FAILED with safe reason |
| OUT_OF_MEMORY | Terminal FAILED in v1; mark empirical profile suspect; do not repeat same placement |
| RUNTIME_EXCEEDED | Terminal FAILED; supervise child termination |
| Lease expiry detected by reaper | Retry if attempts remain; old attempt fenced and slot quarantined |

Budget is three attempts including the first. Backoff after attempt n is min(60 seconds, 2 seconds × 2^(n−1)) plus uniform 0–1 second jitter, persisted using DB time. Retry disposition belongs to the server. Exact fail replay returns the original disposition; a differently classified failure for the same ended attempt returns409. Cancellation is immediately logical-terminal, never retried, and may leave cleanup_pending until physical cleanup completes.

## Batch boundaries

Batch members share tenant, immutable model digest, adapter/runtime digest, normalized config, shape bucket and resource profile. Defaults are max8 and max25ms gathering wait for the certified mock adapter; Boltz max1. All members get individual job fences, attempts, leases and output manifests. The physical slot has one cohort occupant generation. Failure of one member must not publish another member's output under its job ID. A cancelled member is discarded; surviving members may finish. Partial publication is allowed; atomic all-members publication is not promised.

## Errors and backpressure

Use Error schema everywhere; never return internal paths, tokens, stack traces or scientific inputs. Common codes are VALIDATION_FAILED, IDEMPOTENCY_CONFLICT, STALE_LEASE, INVALID_STATE, CAPACITY_UNAVAILABLE, QUOTA_EXCEEDED, STORAGE_UNAVAILABLE and INTEGRITY_FAILURE. Unknown and cross-tenant object IDs both return404. Unsupported public worker operations return403. Tenant limits return429 and Retry-After; global admission closure or DB/store outage returns503. Empty queue is a successful empty claim, not an error. Suggested polling is one second with jitter, extending to five seconds when idle. No push notification is needed for correctness.

## Cohort cleanup and provenance retrieval

ClaimGrant includes the slot `occupant_generation`, shared by every member of its execution cohort. Cleanup's attempt_ids must equal the original persisted cohort membership, including already terminal or cancelled members; a subset cannot free the slot. The server additionally verifies every member lacks a running child according to the trusted supervisor attestation and that the caller is authorized for the generation. Replaying cleanup for an already idle same generation is harmless; a newer generation conflicts.

PublishedResult returns the complete original ExecutionManifest as well as its digest. Its ResultManifest includes observed execution provenance: actual runtime/image/model digest, source revision, device description, framework/driver versions, precision and deterministic settings. The server recomputes digests and rejects a model/runtime identity outside the registered grant; hardware differences must be surfaced rather than silently omitted. Seeds and normalized input/config provenance are in the original execution manifest. A missing scientific dependency digest prevents a claim of reproducible execution and must fail adapter validation when that dependency was used.

## Attempt-scoped reads

A worker downloading artifact bytes must send its current session, epoch, attempt ID and job fence in the four worker proof headers on the shared content route. The API checks that the worker credential owns the active session and current unexpired attempt and that the artifact is an immutable input or candidate for that attempt. Use a short ordered DB check before streaming. Bound transfer time, verify the checksum in the supervisor and recheck authority separately for mutation. An expired grant may never authorize a new stream. Tenant tokens use tenant ownership and publication rules.
