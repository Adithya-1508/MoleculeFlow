# M1 durable job lifecycle acceptance

**Technical verdict: PASS.** Assessed on 2026-11-20 against accepted
`main` at `184d8c22194cfdee7fce3617ee28a6538c2c9de6`. The owner accepted all
three implementation tasks after independent review. Consolidated milestone
sign-off and v0.2.0 release authorization remain with the owner.

| Task | Accepted merge commit | Verification |
| --- | --- | --- |
| T101 durable submission | `f9405103fb05313718f2543a7b096e229d7bad74` | [PR #7](https://github.com/Adithya-1508/MoleculeFlow/pull/7), [T101 report](t101-verification.md), [post-merge CI](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44308378666) |
| T102 tenant inputs | `2581cf5c7cbd1359d1be6ecba20dc64aaa0a00c2` | [PR #8](https://github.com/Adithya-1508/MoleculeFlow/pull/8), [T102 report](t102-verification.md), [post-merge CI](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44345979809) |
| T103 query and cancellation | `184d8c22194cfdee7fce3617ee28a6538c2c9de6` | [PR #9](https://github.com/Adithya-1508/MoleculeFlow/pull/9), [T103 report](t103-verification.md), [post-merge CI](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44731509614) |

`git fetch origin main` and `git rev-parse origin/main` exited 0. The
checkout was clean before creating `docs/m1-acceptance` from the verified
commit. The isolated PR-Agent worktree stayed at
`938854a05e2bc49c5cf579f47e6f603d1dac114f`. The accepted deterministic run
on the exact main SHA passed 173 tests in 124.57 s with one warning.

## Requirement traceability

| ID | Result | Observed evidence |
| --- | --- | --- |
| FR-M1-01 | PASS | Submission returned 201 and replay returned 200 for the same job. The Job and digest survived restart. The response-loss test recovered the committed job across API and database restart. [Live quickstart](#consolidated-live-http-quickstart), [T101](t101-verification.md#local-verification) |
| FR-M1-02 | PASS | Uploaded 23 synthetic bytes, verified the stored digest and downloaded exact bytes before restart, after restart and after cancellation. The other tenant received 404. [Live quickstart](#consolidated-live-http-quickstart), [T102](t102-verification.md#acceptance-evidence) |
| FR-M1-03 | PASS | Location resolved to a canonical Job. Tenant listing and cursor continuation worked after restart. Both cancellations returned 200 and one audit event committed. [Live quickstart](#consolidated-live-http-quickstart), [T103](t103-verification.md#requirement-evidence) |
| NFR-M1-01 | PASS | Changed same-key request returned 409. Two-session replay and quota races returned 200/201, 201/429 and 201/503 for replay, tenant cap and global cap. Each left one job. [Live quickstart](#consolidated-live-http-quickstart), [T101](t101-verification.md#independent-review-remediation) |
| NFR-M1-02 | PASS | Chunked transfer enforced actual bytes independently of Content-Length. Tests covered the 64 MiB bound, checksum assertion, corrupt reads, symlinks, traversal and no-clobber publication. [T102](t102-verification.md#acceptance-evidence) |
| NFR-M1-03 | PASS | The restart cursor resolved the next job. The other tenant had an empty list and received the same generic 404 as an unknown ID for each resource type. Accepted fixtures traversed 202 distinct jobs and checked tied timestamps, filter binding and invalid cursors. [Live quickstart](#consolidated-live-http-quickstart), [T103](t103-verification.md#requirement-evidence) |
| TEST-M1-01 | PASS | Live same-key replay and restart, committed response-loss recovery, independent manifest golden vectors, and real PostgreSQL admission races. [T101](t101-verification.md#scope-and-compatibility), [local evidence](t101-verification.md#local-verification) |
| TEST-M1-02 | PASS | Stream, digest, malformed and unsupported input, cross-tenant denial, corrupt read, publication failure, and conservative cleanup tests. [T102](t102-verification.md#acceptance-evidence), [reclamation evidence](t102-verification.md#final-targeted-remediation) |
| TEST-M1-03 | PASS | Stable pages, generic 404s, idempotent cancellation, release of quota, two-session cancellation/submission race, and transaction rollback on audit insertion failure. [Live quickstart](#consolidated-live-http-quickstart), [T103](t103-verification.md#requirement-evidence) |

The [M1 specification](../../specs/002-job-lifecycle/spec.md),
[canonical contracts](../../contracts/README.md) and
[repository traceability](../../TRACEABILITY.md) define the acceptance scope.

## Constitution gates

| Principle | Result | Applicable M1 requirement and evidence | Remaining limitation |
| --- | --- | --- | --- |
| C1 Durable acknowledgment | PASS | FR-M1-01/02 and TEST-M1-01/02. Acknowledged jobs and verified inputs survived an ambiguous response and restart. [T101](t101-verification.md#local-verification), [T102](t102-verification.md#acceptance-evidence) | Durability assumes intact PostgreSQL and a functioning Linux-local artifact volume. Physical power loss, disk loss and failover were outside the verification envelope. |
| C2 Explicit transitions | PASS | FR-M1-01/03 and TEST-M1-01/03. Submission and queued cancellation committed with their audit events. Real PostgreSQL races and event insertion failures exercised locking and rollback. [T101](t101-verification.md#local-verification), [T103](t103-verification.md#requirement-evidence) | Worker ownership, lease expiry, renewal and fencing apply when the worker and recovery milestones implement those transitions. |
| C3 One publication | Not applicable | M1 has no worker result publication requirement. TEST-M1-02 verified input no-clobber publication and interrupted upload handling. [T102](t102-verification.md#acceptance-evidence) | Winning result publication, stale-worker rejection and retry of execution require worker and recovery support. |
| C4 Contracts before implementation | PASS | TEST-M1-01/02/03. Approved [ADR 0002](../adr/0002-submission-manifest.md), [0003](../adr/0003-input-artifacts.md) and [0004](../adr/0004-job-query-cancellation.md) define the manifest, artifact and query contracts. The validator passed OpenAPI, schemas, examples, links and traceability. Validated-prefix upgrades and rollback passed. [Verification record](#regression-and-integrity) | Later worker and result routes remain contract designs. |
| C5 Resource and data boundaries | PASS | NFR-M1-01/02/03. Tests verified scoped tenant identity, generic 404s, bounded streams and quotas, and separate role privileges. [T101](t101-verification.md#independent-review-remediation), [T102](t102-verification.md#final-targeted-remediation), [T103](t103-verification.md#targeted-review-remediation) | Worker identity, process execution containment and GPU device reuse apply to future execution and scheduling milestones. |
| C6 Reproducibility with scope | PASS | FR-M1-01/02 and TEST-M1-01. RFC 8785 golden vectors and a post-restart rehash matched the immutable manifest digest binding resolved inputs, model and adapter digests, configuration, seed and runtime. [T101](t101-verification.md#scope-and-compatibility), [live quickstart](#consolidated-live-http-quickstart) | This verifies submission provenance. Adapter execution reproducibility and scientific validity require later evidence. |
| C7 Operability and evidence | PASS | TEST-M1-01/02/03. Migration and API readiness, ordered durable events, sanitized errors, command records and workload samples were verified. [T103](t103-verification.md#requirement-evidence), [verification record](#regression-and-integrity) | Trace export, telemetry correlation and benchmark claims are deferred to M8–M9. Timings below are single fixture observations. |
| C8 Minimum operating complexity | PASS | NFR-M1-01/02 and TEST-M1-01/02/03. One Python API and PostgreSQL authority on the declared CPU-only profile met the sampled service budget. [Resource observations](#resource-observations) | The profile covers local validation on the declared 8 GB host. Multi-host operation and production sizing remain future work. |

See the [ratified constitution v0.3.0](../../.specify/memory/constitution.md)
and [M0 acceptance evidence](m0-acceptance.md).

## Consolidated live HTTP quickstart

On a fresh PostgreSQL 17.12 Compose project and native WSL2 ext4, the
[quickstart](../../specs/002-job-lifecycle/quickstart.md) ran with migrations
000–003, the five provisioned roles, scoped randomly generated tenant tokens,
an independent cursor key held across restarts, and one enabled mock model.
A temporary client drove real HTTP to two independently started Uvicorn
processes. The API inherited only its submission and artifact credentials.
The SQL checks used the separate owner connection. Credentials, payloads and
cursor values were excluded from the observation log.

| Check | Observed result and single request timings |
| --- | --- |
| Readiness and discovery | Compose PostgreSQL healthy. API health 200 (42.20 ms), readiness 200 (79.59 ms). Discovery returned 401 without a bearer and 200 (151.21 ms) with an authorized tenant and the canonical enabled mock metadata. |
| Input integrity | Upload 201 (323.03 ms) with independent SHA-256 assertion. Verified download 200 (199.72 ms). Returned bytes and checksum header matched the synthetic input. |
| Submit and inspect | 201 with Location (115.62 ms), identical replay 200 (91.73 ms), Location 200 (63.61 ms) with the same canonical queued Job. |
| Listing and restart | Page of size one returned the newest job (83.76 ms). After restarting PostgreSQL and API, readiness returned 200 (70.52 ms), Location returned the identical queued Job (63.93 ms), and the original input was readable (91.49 ms). Cursor continuation returned the next job (67.45 ms), and the second tenant's list was empty (59.44 ms). |
| Conflict and isolation | Changed request under the original key returned 409 (63.81 ms). Cross-tenant artifact and job reads returned generic 404 (51.21 and 59.63 ms), with the same error code and message as missing IDs of each kind. |
| Cancel and replay | Two cancellations returned the same CANCELLED job with HTTP 200 (67.48 and 83.05 ms). Original submission replay returned 200 (59.95 ms) with the cancelled job ID. SQL showed one `JOB_ACCEPTED` and one `JOB_CANCELLED` in order. |
| Quotas and retained storage | The fresh replacement key returned 429 while the two-job quota was full (79.69 ms) and 201 after cancelling (83.53 ms). A new upload reservation returned 429 (43.67 ms) under the deliberately reduced storage limit. The original read still returned 200 (7.59 ms). SQL counted one verified input charged exactly 23 bytes before and after cancellation, preserved its reference and independently reproduced the immutable manifest digest. |
| Migration integrity | Applied 000–003. All four ledger rows, SQL hashes and applied timestamps matched after restart and an idempotent migration rerun. |

`bash scripts/verify_postgres.sh .tmp/test_consolidated_m1.py` exited 0 with
one passing live scenario in 11.86 s and one inherited Starlette warning.
Compose teardown and the retained volume check both exited 0. The temporary
verification script and its result are separate from the 173-test baseline.

## Independent reliability evidence

| Evidence retained | Accepted record |
| --- | --- |
| Concurrent submission, tenant/global quota, exact replay at quota, response-loss recovery, manifest golden vector and restart rehash | [T101 local verification](t101-verification.md#local-verification), [T101 independent review](t101-verification.md#independent-review-remediation) |
| Stream limits, corrupt reads, traversal protection, durable registration and interrupted filesystem operations | [T102 acceptance evidence](t102-verification.md#acceptance-evidence), [T102 independent review](t102-verification.md#independent-review-remediation) |
| Upload/reconciler credential separation, filesystem failure and retained charge until physical reclamation | [T102 final targeted remediation](t102-verification.md#final-targeted-remediation) |
| Cancellation versus submission/cancellation, rollback on audit failure, response replay, stable cursor order and index evidence | [T103 requirement evidence](t103-verification.md#requirement-evidence) |
| Migration contention, exact function ACL and role membership drift, rollback and validated 002 prefix upgrades | [T103 targeted remediation](t103-verification.md#targeted-review-remediation), [T103 requirement evidence](t103-verification.md#requirement-evidence), [T102 migration verification](t102-verification.md#independent-review-remediation) |

## Regression and integrity

| Command from the accepted snapshot | Exit | Output |
| --- | ---: | --- |
| `uv sync --locked --all-groups --no-python-downloads --python "$(uv python find 3.12.13)"` | 0 | Fresh native environment, 57 packages resolved and 54 installed |
| `uv run --no-sync ruff check .` | 0 | All checks passed |
| `uv run --no-sync ruff format --check moleculeflow scripts src tests` | 0 | 19 files formatted |
| `uv run --no-sync mypy` | 0 | Strict checks passed across 18 source files |
| `uv run --no-sync python scripts/validate_contracts.py` | 0 | Contracts, examples, local links, traceability and upstream integrity passed |
| `bash scripts/verify_postgres.sh` | 124 (test deadline) | Two unfiltered native runs reached the 180 s harness deadline |
| `bash scripts/verify_postgres.sh -m 'not m1'` | 0 | 66 passed in 42.70 s |
| `bash scripts/verify_postgres.sh -m m1 -k t103` | 0 | 29 passed in 37.47 s |
| `bash .tmp/verify_postgres_fixed_port.sh -m m1 -k 'not t103'` | 0 | 78 passed in 100.27 s with a fixed loopback port in the disposable harness copy |
| `sha256sum migrations/*.sql uv.lock` | 0 | Matched accepted main and the Windows checkout |

The three native selections covered 173 distinct JUnit cases with zero
failures and zero skips. Each emitted the inherited Starlette TestClient
deprecation warning. The original unfiltered workflow passed all 173 on
[accepted main](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44731509614).

Two unfiltered native attempts timed out. The WSL launcher subsequently
returned `Wsl/Service/0x8007274c`, and the Ubuntu Docker socket was temporarily
absent. Restarting the WSL2 VM and Docker restored access. In the first
other-M1 selection, Compose returned port `0` after a healthy PostgreSQL
restart. The replay test and the subsequent fixture failed to connect.
A fresh project's dynamic port query returned `0` at startup. To verify
the affected selection, a disposable copy of the harness used an explicitly
allocated loopback port. The committed harness, tests, service definition
and timeout retained their accepted bytes. The fixed-port selection passed
including the committed-response-loss restart and the validated-prefix upgrade.

The WSL evidence is retained under
`~/moleculeflow-m1-184d8c2-acceptance/MoleculeFlow/.tmp/`, including
`m1-quickstart.log`, the three JUnit reports, the failed port-attempt
reports and the per-Compose logs and samples. `git diff --check` and the
canonical validator also passed against the documentation working tree.

| File | SHA-256 |
| --- | --- |
| `000_bootstrap.sql` | `9e56e4faef518a345904efaedfab15661eddd8e0a0fac974cfa3ea87878a6166` |
| `001_lifecycle.sql` | `2276911c55fa49c6aadb5cd076643d08d10c24f9da04200a196cd13fe1e7675b` |
| `002_input_uploads.sql` | `ee7260f556bf57450b6bb4547757297f98508d7f28759f74ace976971729ccc3` |
| `003_job_queries.sql` | `5d807fc1ecd15a9ffcd08ab275eb8e52f1c701742574b6bf6a2a7456463857f2` |
| `uv.lock` | `5c875ffbda077d4a7e85e52ff4a21d1d764299317b0c60e9ceb1bdd6f26fc242` |

All four migrations, the lockfile and runtime files are byte-identical to
the accepted snapshot. The PostgreSQL image is Linux amd64
`postgres@sha256:99d1a998c76487d3abb48b141505bda5dcf8089c0c4cd7be40f75de314fa32f0`.

## Resource observations

- Ubuntu 24.04 on WSL2, CPython 3.12.13, uv 0.11.17, Docker Desktop Linux
  engine 29.1.3 and Docker Compose v2.40.3-desktop.1. WSL2 was configured
  for two CPUs, 3 GiB RAM and 2 GiB swap. Docker reported two CPUs and
  3,051,085,824 visible bytes at quickstart and 3,051,089,920 after the VM
  restart under cgroup v2.
- PostgreSQL 17.12 ran with one CPU, 512 MiB memory and 64 PIDs, with 20
  database connections and 64 MB shared buffers configured.
- The Windows C: volume showed 998,915,772,416 total bytes and
  164,481,486,848 free bytes at preflight, above the 10 GiB physical
  floor. Native WSL2 ext4 showed 1,022,957,191,168 free bytes before the
  live scenario.
- The live scenario recorded PostgreSQL at 73.21 MiB over nine running
  samples and a maximum API process high-water RSS of 79,252 KiB across
  two processes. The separate maxima sum to 150.60 MiB.
- In the three passing regression selections, PostgreSQL peaked at
  84.37, 71.56 and 80.44 MiB across 21, 20 and 47 running samples,
  respectively. The M1 API peaks were 72,728 KiB across two processes
  and 72,708 KiB across 11 processes. The highest separate maxima across
  all passing runs sum to 161.76 MiB.
- The live scenario's WSL-wide available memory was 2,307 MiB before
  startup and 2,267 MiB after teardown. These are aggregate availability
  readbacks. Docker service samples and live API `VmHWM` are separate
  service observations. Sums of separate service maxima are conservative
  comparisons against the 2 GiB service budget.

## Deployment boundary and deferred functionality

The verified deployment is a CPU-only, single-host, loopback service for a
trusted organization. It uses a pinned PostgreSQL 17.12 server and a shared
private Linux-local artifact root with hard links, advisory directory locks
and file and directory fsync. Use separately managed database roles, tenant
bearers and an API-only cursor key. Keep physical disk headroom and retain
matching database and artifact snapshots. See the
[operator guide](development.md#m1-acceptance-workflow) and
[threat model](../security/threat-model.md).

Cursors are filter- and tenant-bound, expire after 24 hours and are invalidated
by key rotation. Page walks observe committed state, so concurrent changes
can affect later pages. Only queued jobs can be newly cancelled. Verified
inputs remain charged. Reconciliation covers eligible unfinished uploads and
runs as a bounded operator operation. Destructive retention and off-host
storage or failover validation remain deferred. Upload bytes are opaque and
the archive-signature checks cover the list in [ADR 0003](../adr/0003-input-artifacts.md).

M2–M10 cover worker leases and execution, automated execution recovery,
resource and GPU scheduling, batching, scientific inference, Kubernetes,
observability, benchmarking and hardened release work. See the
[roadmap](../../ROADMAP.md) and [v0.2.0 release-note draft](v0.2.0-release-notes.md).
