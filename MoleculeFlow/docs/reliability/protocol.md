# MoleculeFlow: distributed correctness research and recommended protocol

Research date: 2026-11-12. Status: proposed design for architecture-owner approval, not implemented or measured. This is an intermediate specialist contribution. `F` denotes documented fact; `D` a design recommendation; `A` an assumption requiring validation.

## Source register and evidence boundaries

| ID | Primary source | Verified fact used |
|---|---|---|
| R1 | https://www.postgresql.org/docs/current/sql-select.html | `SKIP LOCKED` is suitable for competing consumers of a queue-like table, but gives an inconsistent view and is not a general-purpose consistency solution. |
| R2 | https://www.postgresql.org/docs/current/runtime-config-wal.html | Durable local acknowledgment requires WAL flush; asynchronous commit can lose recently acknowledged transactions. |
| R3 | https://www.postgresql.org/docs/current/transaction-iso.html | At READ COMMITTED, locked updates re-evaluate predicates after concurrent changes; serializable transactions require retry handling. |
| R4 | https://www.postgresql.org/docs/current/functions-datetime.html | `clock_timestamp()` advances during a transaction whereas `current_timestamp` is transaction-start time. |
| R5 | https://redis.io/docs/latest/develop/data-types/streams/ | Consumer groups retain pending entries until acknowledgment and support recovery by claiming abandoned deliveries; persistence and replication choices are separate. |
| R6 | https://redis.io/docs/latest/commands/xautoclaim/ | Claiming changes delivery ownership; missing stream entries can be removed from the pending list while scanning. |
| R7 | https://docs.temporal.io/temporal | Temporal durably tracks execution progress through failures. |
| R8 | https://github.com/temporalio/documentation/blob/main/docs/develop/python/best-practices/error-handling.mdx | Activities may execute more than once and should be idempotent. |
| R9 | https://kubernetes.io/docs/concepts/workloads/controllers/job/ | Even a one-completion, one-parallelism Job can start the same program twice. |
| R10 | https://kubernetes.io/docs/tasks/manage-gpus/scheduling-gpus/ | GPU device plugins expose extended resources; GPU request and limit must be equal when both are supplied. |
| R11 | https://kserve.github.io/website/docs/concepts/architecture/control-plane | KServe reconciles model-serving resources and coordinates Kubernetes lifecycle/autoscaling. |
| R12 | https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html | S3 supports conditional writes to prevent overwrites, with provider-specific behavior and preconditions. |
| R13 | https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity.html | Object checksums are available; digest verification is distinct from publication of application metadata. |

S3 facts above are not proof that every compatible storage implementation supports identical conditions. Storage conformance tests are mandatory before admitting a backend. These sources document infrastructure semantics; they do not prove MoleculeFlow throughput, fault tolerance, or scientific accuracy.

## Architectural decision recommendations

| Candidate | Recommendation | Reason, alternative, and reconsideration trigger |
|---|---|---|
| Python 3.12 / FastAPI | Retain initially; pin supported dependency versions during M0 | One language for API, scheduling policy, lifecycle, mock and scientific adapter; CPU-heavy inference executes outside API process. Go familiarity alone is not a performance argument. |
| Separate Go scheduler | Defer | SQL correctness and model execution dominate early risks. Profile policy selection, transaction duration and contention before adding a language/service. Extract Go only after equivalent Python workload misses an approved budget and a measured prototype materially improves it. |
| PostgreSQL | Retain as authoritative queue and lifecycle store | A claim transaction can atomically assign ownership and update state without a second durability system. Use bounded polling, partial eligibility indexes and short transactions. PostgreSQL is not assumed unlimited; benchmark contention and storage churn. |
| Redis Streams | Omit in v1 | No demonstrated need for a separate delivery log; retaining it adds outbox, replay, trimming and duplicate-delivery policy. If adopted later, DB outbox publication and inbox/job fencing are mandatory; Redis delivery is only a hint to attempt a DB claim. Never make Redis ownership authoritative. |
| Transactional outbox | Not required for v1 dispatch | Job row itself is durable work. Events are written transactionally into DB, but optional telemetry export is not delivery infrastructure. Add an outbox only for an external durable consumer requirement such as notifications or broker migration. |
| Reconciliation | Required but narrow | A reaper repairs expired attempts and a storage reconciler handles orphan uploads; no queue-vs-DB reconciliation when no queue exists. Each can run as a mode of the same Python package. |
| Push vs pull | Workers pull through authenticated internal API | Worker advertises a free slot and never prefetches beyond available capacity. It receives only committed assignments. Workers have no direct DB access. Internal API co-locates policy with transaction boundaries. |
| Scheduler service boundary | Logical module, no mandatory network service | Stateless claim requests may run on multiple API replicas. Reaper is separately runnable to isolate lifecycle loops, but same codebase/image and schema. |
| Kubernetes Jobs | Use only for migrations, finite verification or optional future cold workloads | Warm model pools should be Deployments; Kubernetes manages worker capacity and physical GPU allocation. MoleculeFlow manages inference jobs. This avoids nested retry authorities and per-job model cold starts. |
| KServe | Learn lifecycle and readiness separation; do not depend on it | Its serving resource model is useful for model endpoints; MoleculeFlow centers on durable long-running scientific jobs. Avoid reproducing its general model-serving control plane. |
| Temporal | Reconsider if workflows become durable multi-step DAGs | Proven orchestration avoids inventing workflows; for a solo developer building a single-job scheduler, its operational footprint and a second state model are unnecessary. Do not claim MoleculeFlow replaces Temporal. |

## Durability boundary and explicit guarantees

D: Job acknowledgment means the PostgreSQL submission transaction has committed with `fsync=on` and `synchronous_commit=on`, and every referenced input is already verified and durably stored. The guarantee covers recoverable process/OS crash with functioning durable media. A single-node setup does not promise survival of disk destruction, data-volume deletion, compromised administrator, asynchronous failover or correlated storage failure. Production-reference RPO must be defined against a tested backup/replication configuration, not inferred from the API protocol. If COMMIT outcome is uncertain, client retries the same idempotency key; API must never create a second logical submission merely because response delivery failed.

D: Eligible work can execute multiple times under recovery. Attempts can overlap. Publication is at most one immutable logical result set per job, committed transactionally in PostgreSQL. There is no exactly-once computation, external side-effect guarantee or guarantee of bitwise deterministic GPU results. All user-visible lifecycle reads use the authoritative primary for consistency; read replicas may serve explicitly stale diagnostics only.

## State model

Use `QUEUED`, `RUNNING`, `RETRY_WAIT`, `SUCCEEDED`, `FAILED`, `CANCELLED`. Do not retain PENDING merely for aesthetics: submission validates before transaction and starts QUEUED. Artifact upload has its own state. If future asynchronous admission genuinely needs PENDING, introduce it with a migration and separately specified timeout/recovery.

| Origin | Destination | Condition and atomic effects |
|---|---|---|
| absent | QUEUED | Valid immutable model/input records, quota accepted, unique tenant/idempotency key, event inserted in one transaction. |
| QUEUED | RUNNING | Eligible job locked, active slot locked, fence incremented, attempt created, capacity reserved, lease deadline set, event appended. RUNNING includes model preparation and upload, recorded as attempt phase. |
| RUNNING | RUNNING | Current owner, slot and fence after locking, unexpired lease and deadline. Commit lease expiry and LEASE_RENEWED atomically. |
| RUNNING | SUCCEEDED | Current unexpired attempt and fence; immutable output records verified; result manifest and terminal event committed atomically. |
| RUNNING | RETRY_WAIT | Retryable failure or lease expiration; attempt ended; retry count consumed; bounded backoff recorded. |
| RUNNING | FAILED | Nonretryable error or retry budget exhausted. |
| RETRY_WAIT | QUEUED | Backoff elapsed and no terminal override; event and eligibility update atomic. |
| QUEUED / RETRY_WAIT / RUNNING | CANCELLED | Authorized cancel takes job lock; terminal decision and fence invalidation occur atomically; no future result publication. |
| QUEUED / RETRY_WAIT | FAILED | Max queue age or explicit configured hard expiry; reason distinguishes infeasible/no-capacity/deadline policy. |
| Terminal | same terminal | Read-only idempotent replay where payload identity matches; never mutate result or restart. |

A RUNNING cancellation is logically terminal immediately. `cleanup_pending` records physical process termination separately. A cancelled job may still consume compute briefly. It is never retried. SUCCEEDED/FAILED cancellation returns conflict; repeated CANCELLED request returns the cancelled record. Client-requested rerun creates a new job ID with provenance pointing to its predecessor.

## Authoritative claim and lease protocol

Identifiers: UUID job_id and attempt_id; UUID worker_session_id unique per worker process incarnation; job fence is an increasing nonnegative 64-bit integer; exhaustion fails closed. A worker identity may create a new session but cannot reuse an old session token. Auth binds sessions to permitted pools, models and resource classes.

1. Worker confirms its slot is physically idle, with prior subprocess gone; calls claim with session, slot, accepted model versions, capabilities and request nonce. Slot capacity is server-approved, not blindly trusted from client.
2. API establishes a short READ COMMITTED transaction. Deterministic lock order is tenant quota, worker/session slot, job, attempt, artifact records (sorted IDs within each class). Candidate lookup may happen unlocked; all predicates are rechecked after locking. Multi-row batches lock jobs in sorted UUID order.
3. Select a bounded candidate set of eligible QUEUED jobs with `FOR UPDATE SKIP LOCKED`. Match model, memory, GPU class and tenant capacity. The selection policy may be approximate under contention; SKIP LOCKED does not create strict global priority order.
4. Atomically increment fence, insert attempt, reserve slot and tenant allocation, set RUNNING and lease expiry, append event, commit. The response includes immutable execution manifest, attempt_id, fence, session/slot IDs and lease expiry. Never hold a DB transaction during inference, object transfer, model loading or network calls.
5. Lost claim response: worker retries with the same claim nonce. API returns the same live assignment for that session/slot; never assigns a second job while slot is occupied. An expired/revoked grant is returned only as an unusable receipt disposition with cleanup instruction.
6. Worker renews before lease expiration. The transaction follows the lock order below and checks RUNNING, the current attempt, authenticated session and epoch, slot occupant generation, and fence. Sample database time after all required locks. Both lease expiry and attempt deadline must be strictly in the future. Set expiry to the later of current expiry and database time plus the renewal duration, capped by the attempt deadline. Append exactly one [LEASE_RENEWED](../../contracts/events.md) with the resulting expiry in the same transaction. Return success only after commit. If either write fails, roll back both. A rejected renewal changes neither expiry nor the audit stream.
7. Result/failure/cancel-ack operations use the same identity checks. Completion's ownership decision is linearized while holding the job lock; expiry is rechecked after waits using DB wall time, not transaction-start time. Keep transactions short and use statement/lock timeouts. Reaper and completion serialize on that lock. A completion that validly wins the lock can commit even if wall-clock expiry passes after its guarded transition; reaper then observes terminal state.
8. Worker uses a local monotonic timer and conservatively stops attempting publication after renewal cannot be confirmed. This is a resource-saving behavior, not the source of correctness; DB fencing rejects stale commits regardless of client clock.

Suggested configurable starting values, all unmeasured: lease 60 s, renew every 15 s, reaper scan every 5 s; bounded 1 s claim polling with jitter and 5 s idle backoff; transaction statement timeout 5 s and lock timeout 1 s. Recovery eligibility target is lease expiry plus reaper interval and measured transaction delay, not completion within that interval. Network partition, DB outage or capacity shortage can extend elapsed recovery indefinitely; expose those states.

## Critical concurrency traces

| Race | Required outcome / test oracle |
|---|---|
| Claim response lost | Same nonce/session/slot returns same attempt; at most one current slot assignment. |
| Completion vs cancel | Whichever wins authoritative job lock establishes terminal state. Cancel winner rejects completion; completion winner makes cancel conflict. |
| Renewal vs expiry | If renewal guard reads DB time after expiry, reject even before reaper runs. If valid renewal commits first, reaper rechecks the updated expiry and acts only if it is now due. If expiry wins, renewal rejects without an audit event of type LEASE_RENEWED. |
| Stale worker vs retry | Old fence cannot publish, renew, release new slot reservation or alter current attempt. Immutable orphan output may exist but is not a result. |
| Completion response lost | Exact same attempt and result-manifest digest returns already committed result; different manifest returns conflict. Replay succeeds after lease expiry only for the already committed identical terminal record. |
| Reaper vs explicit failure | Exactly one transition consumes the retry decision; compare current attempt and row state under lock. |
| DB restarts during submission | After reconnect, lookup same idempotency key; zero or one committed job, never an acknowledged missing job in the tested failure envelope. |
| GC vs commit | GC tombstones upload metadata under locks; commit refuses tombstone. GC cannot delete a referenced published artifact. |
| Batch member cancellation | Only cancelled member is terminally fenced; unaffected members may publish. Shared subprocess may finish for other members; cancelled output discarded. |

## Physical capacity safety is separate from result fencing

A fencing token protects metadata; it does not stop an old CUDA kernel. Do not release a busy physical GPU slot simply because a job lease expired or cancellation committed. Mark that worker session/slot quarantined until supervisor confirms old subprocess exit and device cleanup; a fresh claim requires an idle trusted slot. Retry can run on another genuinely available worker. Worker restart uses a new session and cannot silently make a prior process disappear.

Local supervisor must hold a per-device OS/process lock while executing and verify child termination before reusing the device. Kubernetes resource ownership should remain exclusive at Pod allocation; do not enable GPU time slicing/MPS by default. If a node is partitioned, replacement on a different node may duplicate execution but not commit. If physical isolation cannot be established, reduce availability and quarantine rather than oversubscribe. Multi-tenant v1 assumes operator-trusted adapter code, not hostile arbitrary code. Different hostile trust domains require dedicated workers/nodes or a stronger runtime isolation design.

## Result and artifact commit protocol

Artifacts are immutable, opaque server-generated references, never client-chosen filesystem paths or arbitrary fetch URLs. Store tenant, exact object version or immutable key, byte size, SHA-256, media type, verification status and retention state. ETag alone is not the content-digest contract.

1. Reserve an output artifact record bound to tenant, job, attempt and fence; get constrained upload authorization.
2. Upload under attempt-scoped immutable key. A storage backend must enforce no overwrite after verification, or pin an exact immutable object version. Workers cannot delete objects or mutate registered metadata. Local storage requires safe rooted paths, atomic no-clobber publication, fsync of file and directory before acknowledging durability.
3. Verify actual bytes/checksum, size and allowed output format outside a job transaction. Verification records bind the exact immutable version, not merely a path whose content may change.
4. In the completion transaction, take job lock and output-record locks, recheck ownership/expiry, ensure outputs are VERIFIED and not tombstoned, insert unique result set `(job_id)`, update SUCCEEDED and append event. A repeated identical commit returns original result.
5. Crash before DB commit leaves a possible orphan, never successful job without referenced output. Crash after commit leaves a result retrievable by job ID. Missing/corrupt object after commit is an integrity incident, not a reason to rerun secretly and replace the published result.
6. Garbage collection first marks unreferenced expired uploads TOMBSTONED in a transaction; later deletes bytes idempotently. Committing a tombstoned upload is forbidden. Grace interval exceeds upload lifetime and retry response uncertainty. Published inputs/results follow explicit retention policy; automatic orphan GC cannot delete them.

No distributed transaction between PostgreSQL and object store is promised. Immutable upload before metadata publication plus orphan cleanup provides a safe order. Store outages during upload keep attempt active while renewals continue within maximum lifetime, or create a typed retryable failure. Artifact validation failure is nonretryable unless transport corruption is explicitly classified.

## Idempotency, quota and fairness

M1 input uploads use the [owner-approved reservation and storage protocol](../adr/0003-input-artifacts.md).
Artifact quota mutations take the global artifact admission lock before the tenant
row and any artifact row. Submission retains its own global admission lock.

Submission key scope is tenant plus endpoint version; require key for POST jobs. Canonical request digest includes resolved immutable model ID, ordered input digests and normalized validated parameters. Same key/same digest returns original job and HTTP 200; first creation 201; same key/different digest 409. Retain keys at least 24 hours from submit and until 24 hours after terminal state, whichever is later. No unbounded assertion of idempotency after retention deletion. Concurrent inserts use unique constraint and read existing record after losing insert; no application-only precheck.

Tenant-level admitted queued-job count, active-resource count and artifact bytes are transactionally reserved using tenant quota rows. A non-locking COUNT before insertion is insufficient. Backpressure returns 429 with Retry-After for tenant limits; global overload returns 503 and bounded retry advice. Bodies, input bytes, queue age, outstanding uploads, claims, connections and per-worker concurrent slots all have limits.

Baseline FIFO within eligible resource/model class; quotas prevent monopolizing all active slots, and age is included in later scheduling priorities. Strict starvation freedom is not claimed under unbounded arrivals or incompatible resource availability. Expose oldest eligible queue age and explicit infeasible resource reasons. A hard max queue lifetime ensures accepted jobs eventually become visible failures when capacity never arrives, under healthy control plane assumptions. Deadline rejection must be configured separately from soft scheduling preferences.

## Safety, liveness and verification

Safety invariants: (S1) at most one logical result set per job; (S2) terminal state never changes; (S3) only current unexpired guarded attempt may publish; (S4) a tenant cannot see or mutate another tenant's jobs/artifacts; (S5) claim plus state/attempt/event is atomic; (S6) actual slot reuse requires confirmed idle state, not lease expiry alone; (S7) verified artifact immutability and publication references survive orphan GC; (S8) every acknowledged job has committed durable metadata within declared failure envelope.

Conditional liveness: under an available DB, functioning reaper, bounded transaction duration, eventual suitable capacity and no permanent storage failure, eligible work is eventually attempted; abandoned work becomes retry-eligible or terminally failed after bounded detection plus processing delay; retry budgets and maximum job lifetime prevent silent infinite retry. During partitions the platform chooses safe publication and may sacrifice progress.

Test plan: a deterministic state-machine simulator enumerates claim, heartbeat, expiry, cancel, commit, GC and response loss interleavings for two workers, one job and two attempts. Property-based tests generate longer traces and assert invariants. Actual PostgreSQL concurrency tests use barriers to force every race above; SQLite is not a substitute. Kill API before/after COMMIT, kill worker before/after upload and result commit, stop DB, partition worker-to-API, corrupt artifact bytes, exceed quota concurrently, lose result response. Optional TLA+ model is justified for fencing/cancel/publication safety, but bounded model checking is not proof of unbounded implementation correctness. CI should run deterministic protocol tests; hardware-dependent GPU process termination must have separate evidence.

Security baseline: TLS outside loopback, scoped service tokens for worker sessions, separate operator/user permissions, tenant filters enforced on every lookup, server-controlled object keys, no user-supplied executable/model import paths, curated signed or pinned model packages, secrets excluded from traces, request size limits, rate limits, and constrained egress. Network-isolate workers from DB. External sequence/MSA services are disabled until explicitly configured because they disclose scientific inputs. Audit configuration/model/role changes and cancellation identity. Do not frame this as internet-safe multi-tenant hosting until M10's authorization and isolation tests pass.

## Normative transaction refinements

These rules resolve review findings and take precedence over abbreviated research descriptions above.

- The lock order for **all** mutations is tenant quota row, approved physical slot and current session, job rows sorted by UUID, attempt rows sorted by UUID, then artifact rows sorted by UUID. Read candidate identifiers without locks, acquire the subset of locks needed in order, and revalidate ownership and membership. A transition that changes quotas or slot allocation must acquire their locks first. Quota row locks bound claim concurrency per tenant. M5 only batches a single tenant. Bounded deadlock/serialization retries use the same operation key or attempt identity. A lease guard samples `clock_timestamp()` after **all** required locks, including artifacts. Hold no storage/network IO inside the transaction. Reserve connection capacity for renewals and reaper.
- A physical slot is an operator-approved durable device or CPU slot identity distinct from the worker session. A fresh boot increments the epoch but cannot release an occupied slot. Quarantine an expired or revoked slot until the supervisor proves exit for the previous occupant generation or an operator verifies isolation. An old session cannot release a newer occupant. A valid completion closes logical authority but still requires confirmed physical cleanup to advertise idle.
- Persist an upload reservation before bytes transfer. Use per-reservation immutable names with a bounded server writer timeout. After byte verification and durable write, take the relevant locks and mark the artifact verified only if its reservation is still live. GC first tombstones an unreferenced record, then waits beyond the hard transfer lifetime and response grace before exact-version deletion. Sweep object inventory for late orphan writes under the reserved namespace. DB tombstone remains authoritative throughout.
- An authenticated replay resolves the existing submission key before mutable catalog admission, input freshness or quota checks. Normalize using the original resolved defaults and digest. Exact replay returns the existing job. A mismatch returns conflict. Retain keys at least 24 hours from submit and until 24 hours after terminal state, whichever is later.
- Claims preserve a receipt through the active lease and 24 hours afterward. A repeat claim returns the original grant identities and current disposition. A grant whose authority is gone is unusable for execution and requires local cleanup. Receipt retention is swept by time (default 7 days, 24-hour database floor) only after all carried grants are terminal/revoked plus retention; the receipt becomes a tombstone for one further retention period so late replays return TERMINAL and never assign new work. Idle sessions without attempt provenance or in-retention receipts/tombstones are swept on the same schedule.
- After restore from backup, disable worker and client traffic, revoke previous worker credentials and sessions, fence or quarantine pre-restore devices, verify referenced object versions, and reconcile restored active attempts before reopening. Do not rely on fences alone after a database rollback.

## Initial bounds and retry policy

| Parameter | Development default |
|---|---:|
| Tenant outstanding nonterminal jobs | 100 |
| Global outstanding nonterminal jobs | 1000 |
| Tenant verified and reserved artifact bytes | 512 MiB |
| Attempts including first | 3 |
| Job maximum queue residence from submission | 24 h |
| Retry backoff after attempt n | min(60 s, 2 s × 2^(n−1)) plus 0–1 s jitter |
| Lease / renew / reaper | 60 s / 15 s / 5 s |
| Reaper batch | 100 |
| Candidate scan cap per pull | 64 |
| Physical worker capacity | 1 slot per supervisor |

Resolve runtime and request size bounds from the model catalog and canonical wire contract. Cap renewal by the attempt runtime limit. Use database time to persist retry eligibility. Retry lease loss, transient infrastructure failure and controlled worker shutdown. Validation, disallowed model, corruption at source and deterministic adapter errors fail terminally. OOM fails with a typed reason and marks its profile suspect. It does not retry the same placement. Soft deadline remains a ranking input. A separate maximum lifetime makes blocked jobs visibly terminal with a reason. All numeric limits are proposed and subject to measured adjustment.

A supervisor stores child process identity with the occupant generation before launch. On Linux use a dedicated process group or cgroup and verify all members are gone. Never trust a numeric PID without its start identity. Device lock acquisition alone is insufficient after a supervisor crash, because an orphaned child may survive. For the default M2 local profile, operator repair is required if a replacement boot cannot prove exit. On Kubernetes, exclusive device allocation and container teardown must be validated against the selected device plugin. A partitioned node stays quarantined until its allocation can be verified or fenced.
