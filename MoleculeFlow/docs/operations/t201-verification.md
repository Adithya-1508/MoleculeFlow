# T201 worker registration and durable claiming

Remote `main` base is `210f6cd5a0b51f0446a61259291a5f8cb2eb61bf`. The
independent review examined `c9758585b429c474c064166505f94facc0b6a276`.
The remediation below is evidence for independent re-review.

## Review reproductions and remediation

The failing-before run used the reviewed production tree with only the new
tests added. `bash scripts/verify_postgres.sh -k t201_review_f` exited 1
with eight failures. The pinned PostgreSQL engine was 17.12, Linux amd64,
on Ubuntu 24.04 WSL2. The retained transcript is
`.tmp/moleculeflow-t003-1796195647-604/pytest.txt` in the native verification
copy.

The reviewed worker login could update `current_session_id`, `worker_epoch`,
`slot_state`, `occupant_generation`, and `occupant_attempt_id` directly. It
could insert into `worker_sessions`, `attempts`, and `claim_receipts`. The
revision removes those grants, all direct application table reads, and the
old execute grants on the standalone lock and advancement routines.

| Finding | Before | Revision and passing readback |
| --- | --- | --- |
| F1 | The real worker SQL login cleared a BUSY occupant. Direct session, attempt, and receipt inserts reached unique-constraint checks, demonstrating granted write authority. | Migration 004 grants only ledger SELECT, schema USAGE, and EXECUTE on `register_worker` and `claim_worker`. These routines authenticate the credential and validate worker, session, epoch, and slot under locks. PostgreSQL allocated the attempt, event, receipt, and slot atomically. Unauthorized DML and credential-hash reads returned insufficient privilege. Mismatched proofs and alternate isolation were rejected. An injected audit trigger failure and an injected SQL failure after receipt insertion each restored QUEUED, fence 0, empty slot, and zero attempts, receipts and successful claim events. |
| F2 | With tenant A's oldest job locked, the endpoint returned an empty receipt while tenant B had eligible work. | `claim_worker` considers at most 64 candidates in availability order. A skipped candidate releases its subtransaction locks before the next tenant is considered. Tenant A remained QUEUED. The sole durable attempt and receipt belonged to tenant B. |
| F3 | A worker observed waiting on the input row took an ACTIVE lease after the job crossed 24 hours. | The guarded routine samples PostgreSQL time after locking the tenant, slot, session, job, policy, inputs, and admission counter. The blocked job stayed QUEUED at fence 0 and its receipt remained empty on replay. |
| F4 | Revoking SELECT on `jobs.manifest_bytes` left readiness at 200 and a claim at 503. | The guarded database operation reads the immutable manifest under owner privileges. The runtime login has no direct manifest SELECT dependency. Catalog validation checks the entire worker role contract, including grants on the ledger and routines, forbidden table and column privileges, public and default ACLs, role membership, owners, and safe routine search paths. The drift tests apply and remove one change at a time, including restoring readiness after each change. |
| F5 | Both concurrent fresh polls succeeded at the simulated final receipt admission. | A database-wide counter is locked last and updated in the same transaction as the receipt. With one admission left, one poll persisted an empty receipt and the other returned 503. A filled budget preserves empty replay after 25 hours, preserves grant replay, and rejects same-worker reuse from a new boot. |

The revised endpoints preserve the v1 wire schemas. Deleting receipts would allow old
UUIDs to return as new requests. Permanent tombstones would still grow with
polling. The bounded lifetime admission policy keeps every accepted receipt
and returns backpressure for fresh requests at capacity. Sustained polling
can exhaust the budget and pause fresh claims pending operator action.

Revised migration 004 SQL SHA-256 is
`1043afef7b24f873c4dbed94e11314f566a2c22e7343327a079898185cd24148`.
The PostgreSQL 17.12 catalog fingerprint is
`0aeac3dfa2c5ac1f59486c0434d551f796b14753513a4e3b5fdbaac9a6dc950d`.
The actual catalog and ACL probe exited 0. Accepted versions 000–003 and
`uv.lock` matched the base.

### Remediation verification

The Linux runs used CPython 3.12.13, uv 0.11.17, and Docker Desktop
29.1.3 on WSL2. The PostgreSQL 17.12 image digest was
`sha256:99d1a998c76487d3abb48b141505bda5dcf8089c0c4cd7be40f75de314fa32f0`.
The database container used a one-CPU, 512 MiB, 64-PID limit with 20
connections and 64 MB shared buffers.

| Command | Exit | Result |
| --- | ---: | --- |
| `bash scripts/verify_postgres.sh -k t201_review_f` | 1 | Eight failing cases on the reviewed revision reproduced all five findings |
| `bash scripts/verify_postgres.sh .tmp/t201_fingerprint.py` | 0 | One disposable catalog and exact ACL probe passed on the revised 004 |
| `bash scripts/verify_postgres.sh -m m2 --tb=short` | 0 | 29 cases passed in 37.02 seconds during remediation |
| `uv sync --locked --all-groups --no-python-downloads --python 3.12.13` | 0 | 54 installed locked packages checked |
| `uv run --no-sync ruff check .` | 0 | Passed |
| `uv run --no-sync ruff format --check moleculeflow scripts src tests` | 0 | 24 files already formatted |
| `uv run --no-sync mypy` | 0 | Strict checks passed across 22 files |
| `uv run --no-sync python scripts/validate_contracts.py` | 0 | Contract, example, link, traceability and upstream checks passed |
| `bash .tmp/t201-full-harness.sh -v` | 0 | 222 passed, 3 opt-in Lefthook cases skipped, 1 inherited TestClient warning in 213.06 seconds |
| `git diff --check` | 0 | Clean |

The final full run repeated all 29 T201 cases, the M0/M1 suites, and the
upgrade from 003. It confirmed rollback of revised 004, idempotent reruns,
and rejection of the reviewed draft checksum. Worker processes 19504 and
19505 used PostgreSQL backends 425 and 436 and left one live attempt and
two receipts. The full run used a disposable copy of the verification
harness with a 300-second WSL deadline. The transcript and database
diagnostics are in `.tmp/moleculeflow-t003-1796196458-6736/` in the native
verification copy.

## Original implementation evidence

The sections below describe the reviewed revision. The migration checksum,
catalog fingerprint, and test totals in these sections are historical.

## Contract and migration

- `POST /internal/v1/workers/register` resolves the worker bearer against
  operator-owned PostgreSQL inventory. An authorized new boot advances the
  durable epoch. An exact replay returns the prior session. Replacement
  quarantines an unresolved occupant and preserves its attempt and generation.
- `POST /internal/v1/claims` selects work using tenant quota, the approved
  pool and slot, and a bounded `SKIP LOCKED` job scan. The same transaction
  reserves the slot, advances the job fence and state, writes the attempt and
  lease, stores the RFC 8785 execution manifest, and appends `ATTEMPT_CLAIMED`
  and the claim receipt. The response follows commit.
- The v1 request and response fields match OpenAPI and the standalone schemas.
  T201 accepts the existing `max_jobs` range and grants at most one job. The
  operation documentation includes the existing 256 KiB and media-type errors.
  Claim receipts bind the original session and also reserve the request UUID
  across boots of the same worker. T201 retains empty and nonempty receipts.
  The approved protocol, constitution and accepted M1 manifest ADR govern
  these implementation choices. [Worker contract](../../contracts/worker-protocol.md)
- Migration 004 replaces the stale reference to `002_attempts.sql`. Its SQL
  SHA-256 is `e63f28744c6e5d290f1ef8f2ade4d2ac5be8abb7e394e4a1b2b8cb6b14190770`.
  The PostgreSQL 17.12 lifecycle catalog fingerprint is
  `f309c9532646cff91bbb4f17461bd0522c99ba9eec2a15f3a9566f5c871a465e`.
  Migrations 000–003 retain their accepted hashes. A forced SQL failure after
  the 004 DDL preserved the 003 ledger and left the new tables absent. A second
  invocation applied 004 and an idempotent rerun preserved prior ledger rows
  and timestamps. [Accepted M1 checksums](m1-acceptance.md#regression-and-integrity)

## TEST-M2-01

The baseline test-first run exited 1 with seven cases reporting missing
routes. The passing targeted run used Ubuntu 24.04 under WSL2, CPython 3.12.13,
uv 0.11.17, and the pinned Linux amd64 PostgreSQL 17.12 image. Docker exposed
two CPUs and 3,051,085,824 bytes of memory. The PostgreSQL service was limited
to one CPU, 512 MiB and 64 PIDs, with 20 connections and 64 MB shared buffers.

| Observation | PostgreSQL evidence |
| --- | --- |
| Two-process race | Worker PIDs 4749 and 4750 used separate HTTP requests. PostgreSQL backends 150 and 151 both waited on the held tenant quota row. On release, job `18784164-5b92-4d56-8fa8-2f6fa7863118` became RUNNING with attempt `df75a6e2-fe0b-42da-a3cb-1874161ab2a2`, fence 1 and slot generation 1. Readback found one unexpired attempt, one physical reservation, one `ATTEMPT_CLAIMED` event after `JOB_ACCEPTED`, and two receipts, including the empty one. |
| Committed response loss and restart | An ASGI response was discarded after commit. After the API connection closed and PostgreSQL restarted, replay recovered session `981787fe-3af7-4d68-8ae6-20ad7a5c7658` and attempt `24ed2a9f-6d39-4e35-b655-90364712f88d`. Manifest bytes, lease, generation and receipt persisted. The earlier empty receipt remained empty after new work arrived and after restart. |
| Stale authority and identity | An epoch-2 registration preserved and quarantined generation 1. Exact old-boot registration retained its historical session. Its original claim replay was REVOKED and fresh old-session, stale-epoch, and cross-boot request-ID reuse failed. Wrong credentials, worker, slot, pool, runtime, model and resources were rejected. A job for an unmapped tenant stayed QUEUED. A fence change and lease expiry revoked replay, and credential revocation denied it. |
| Lock and quota | A held row lock on the oldest eligible job was skipped. Another job received the slot. A further worker's poll observed the tenant's active-slot limit and committed an empty receipt. |
| Failure injection and duplicate requests | A real SQL failure after writing the receipt and claim transition left the job QUEUED at fence 0, the slot IDLE at generation 0, and zero attempts, receipts or claim events. Concurrent retries of the same request then returned one shared grant and left one receipt. |
| Exhaustion | A saturated epoch, fence and generation were rejected without wrapping, inserting a receipt or changing the queued job. |

Run `bash scripts/verify_postgres.sh -m m2` to reproduce. The targeted run
exited 0 with 10 passed in 20.40 seconds and one inherited Starlette
TestClient warning. The transcript and database diagnostics are under
`.tmp/moleculeflow-t003-1795709303-4251/` in the native verification copy.
[Acceptance harness](../../tests/integration/test_worker_claims.py)

## Regression verification

| Command on native Ubuntu 24.04 WSL2 | Exit | Result |
| --- | ---: | --- |
| `uv sync --locked --all-groups --no-python-downloads --python 3.12.13` | 0 | Checked the 54 installed locked packages |
| `uv run --no-sync ruff check .` | 0 | All checks passed |
| `uv run --no-sync ruff format --check moleculeflow scripts src tests` | 0 | 24 files already formatted |
| `uv run --no-sync mypy` | 0 | Strict checks passed across 22 source files |
| `uv run --no-sync python scripts/validate_contracts.py` | 0 | Contracts, examples, links, traceability and upstream integrity passed |
| `bash .tmp/t201-full-harness.sh -v` | 0 | 203 passed, 3 opt-in Lefthook cases skipped, 1 inherited TestClient warning in 170.46 seconds |

The first unfiltered WSL run exposed an M0 readiness regression in the new
ACL check and reached its 180-second test deadline. PostgreSQL reported
missing schema usage on name-based privilege checks. Resolving objects
through catalog OIDs restored exact-ledger readiness with the read-only
role. The successful full run used a disposable copy of the test harness
with a 300-second WSL deadline. All PostgreSQL cases ran, including accepted
M0 and M1 restart, quota, ACL and rollback cases. The checked-in harness
keeps the existing CI deadline. The full-run transcript and diagnostics
are under `.tmp/moleculeflow-t003-1795709952-16313/` in the native copy.

## Review boundaries

Durability assumes PostgreSQL commits with synchronous commit and fsync on,
functioning storage and the declared single-host database profile. Receipts
accumulate with polls. Any later compaction needs to preserve old request-ID
rejection. A quarantined occupant stays reserved until verified operator
isolation or a subsequently approved recovery path. Worker execution,
renewal, artifact transfer, publication and automated recovery belong to
later tasks.
