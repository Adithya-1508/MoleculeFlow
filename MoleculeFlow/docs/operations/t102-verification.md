# T102 durable input artifact verification

T102 implements the M1 tenant input upload and download endpoints under
[ADR 0003](../adr/0003-input-artifacts.md). The accepted T101 baseline was
`f9405103fb05313718f2543a7b096e229d7bad74`. That commit is the merge
commit of [PR 7](https://github.com/Adithya-1508/MoleculeFlow/pull/7) and
the head of the successful
[post-merge deterministic run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44308378666).
The baseline contains 89 tests.

## Environment and method

Docker Desktop 29.1.3 used its Linux engine on WSL2. It reported two CPUs
and 3,051,089,920 bytes of visible memory under the configured 3 GiB cap.
The Ubuntu 24.04 command endpoint became unavailable for repeatable
Docker verification. The isolated verifier used the same Docker engine,
a Linux filesystem inside the runner, and the project's PostgreSQL 17.12
Compose service. PostgreSQL had a one-CPU, 512 MiB and 64-PID limit.
The runner, which included pytest and the live API subprocesses, had a
one-CPU and 768 MiB limit. PostgreSQL was configured for 20 connections.

Three initial T102 tests failed with HTTP 404 on the accepted baseline
because the routes were absent. The evidence is in
`.tmp/t102-docker-red-12128ef9/check-results.xml` and
`.tmp/t102-docker-red-12128ef9/verification.txt`.

The deterministic workflow uses `bash scripts/verify_postgres.sh`
against a disposable Compose database. It retains JUnit and PostgreSQL
diagnostics on both pass and failure. The isolated local path uses the
same PostgreSQL image and pytest suite. It starts live Uvicorn processes
for network streaming and restarts the actual PostgreSQL container
against its retained volume.

## Local results

| Command | Exit | Observed result |
|---|---:|---|
| `uv sync --locked --all-groups --no-python-downloads --python /usr/local/bin/python3.12` | 0 | Python 3.12.13, uv 0.11.17, 51 packages checked |
| `uv run --no-sync ruff check .` | 0 | Lint passed |
| `uv run --no-sync ruff format --check moleculeflow src scripts tests` | 0 | 17 files formatted |
| `uv run --no-sync mypy` | 0 | 16 source files passed |
| `uv run --no-sync python scripts/validate_contracts.py` | 0 | Canonical contracts, examples, links, traceability and upstream integrity passed |
| `timeout --kill-after=10s 180s uv run --no-sync pytest -s -ra --junitxml=/evidence/check-results.xml` | 0 | 125 passed in 74.99 s, including 89 accepted regressions and 36 new T102 cases |
| `git diff --exit-code origin/main -- migrations/000_bootstrap.sql migrations/001_lifecycle.sql` | 0 | Accepted SQL files are byte-identical |

The runner's Linux-local test path reported OverlayFS. Windows reported
167,095,857,152 free physical-volume bytes. The maximum sampled PostgreSQL
memory was 53.64 MiB across 33 samples. The runner peaked at 268 MiB
across 32 samples. Their separate maxima sum to 321.64 MiB under the
2 GiB budget. A live API streamed 67,108,864 bytes in each direction with
peak RSS of 69,140 KiB, up 8,388 KiB from readiness. The sample log,
command log and JUnit report are under `.tmp/t102-docker-full-836dc50e/`.

## Remote findings

The [initial deterministic run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44319712171)
failed 23 tests. The disk guard required the default 4 GiB global budget above
the 10 GiB free-space floor even for a single 64 MiB reservation. The disk
regression reproduced the HTTP 503 with 96 MiB above the floor in
`.tmp/t102-docker-disk-bda207bd/`. The guard now accounts for outstanding
reservations and keeps the same floor. PostgreSQL still enforces the 4 GiB
global accounted storage limit.

The [corrected deterministic run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44322032871)
passed on `94c5796c9b366483b05b3bf8df8068c47091348c` in
[PR #8](https://github.com/Adithya-1508/MoleculeFlow/pull/8).
GitHub reported 125 passing tests in 40.32 s and 16,552,955,904 bytes
available on the ext4 test filesystem. The test command, Compose teardown,
and retained-volume check exited 0.

The [automatic Gemini review](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44319712018)
failed with a Gemini HTTP 503 `UNAVAILABLE` response. PR-Agent published no
findings. The workflow received no manual rerun.

## Acceptance evidence

| Requirement | Verification |
|---|---|
| FR-M1-02 tenant upload and retrieval | Opaque bytes and empty content, server-generated identity, lowercase media type, exact download bytes and SHA-256. A second tenant receives 404 for both download and submission references. |
| NFR-M1-02 bounded streaming and integrity | Real chunked transfer without Content-Length, inconsistent length at the ASGI boundary, exact 64 MiB upload and download, rooted paths, symlink rejection, no-clobber publication, and corrupted, missing or replaced path checks. |
| TEST-M1-02 invalid input exclusion | Missing, unsupported, parameterized and ambiguous headers, checksum assertion, and every documented archive signature split across ASGI chunks. The cases cover shorter-than-signature and zero-length inputs. |
| Replay and quota | Concurrent same-key requests across two live API processes, separate tenant and global outstanding limits, global byte exhaustion, exact replay at quota, mismatched content or media, and preservation of committed metadata. A 16-byte durable reservation becomes a two-byte verified charge. |
| Publication and cleanup | Failures before publication and during real PostgreSQL registration leave staging or final orphan bytes, respectively. Tombstones retain the reservation cost. A filesystem lock defers reclamation while a late writer has an open staging file, and the expired writer cannot finalize. Repeated cleanup converges without touching verified or job-referenced inputs. |
| Restart and T101 interaction | Lost upload and submission responses, replay against fresh API processes with an intervening PostgreSQL restart, exact artifact identity and download, and independently recomputed submission manifest digest. |
| Migration and credentials | Retains exact SQL for 000 and 001, validates the version 001 prefix, rolls back an interrupted 002, then upgrades and detects catalog drift. The artifact and submission credentials have separate write capabilities. |

## Durability boundary

The tests cover fsync and no-clobber publication on Linux, simulated
interruptions, a PostgreSQL transaction failure, and restart with intact
storage. Physical power-loss testing and other filesystem profiles remain
outside the measured envelope. Orphan cleanup runs as an explicit, bounded
operation. The signature policy covers the documented byte patterns.

## Independent review remediation

Reviewed head `42594bfba68ec6dd41b55f7f21f8af7c0d064436`. The original
review probes and rerun used disposable PostgreSQL 17.12 databases. The
reviewer's output is retained in `.tmp/t102-independent-results.txt`.
The focused failing regressions are in `.tmp/t102-docker-disk-659e1b23/`.

| Finding | Reviewed behavior | Remediation and test oracle |
|---|---|---|
| 1. Filesystem deadlines | Verification returned 503 at 1.641 s on a 1 s budget. The rerun measured 1.632 s. A post-header read ended at 0.351 s on a 0.1 s budget. | Live HTTP tests hold root open, staging, write, directory fsync, publication, verification, or read gates closed through the HTTP deadline. They probe event-loop responsiveness, preserve the original descriptors and directory lock while work remains outstanding, observe prompt overload responses, and verify recovery after release. After headers, the client sees an incomplete transport. A raw client disconnect during publication leaves a charged orphan. |
| 2. Unused disk reservation | A 63 MiB headroom rejection left 64 MiB charged and no files. At 96 MiB, readiness returned 200 but a fresh upload returned 503. | The empty reservation gets a distinct abandonment timestamp and has no staging or reclamation timestamp. At 96 MiB both a fresh upload and original-key retry succeed. Uncertain staging and abandonment failures retain accounting. Independent API processes still enforce real outstanding reservations. |
| 3. Artifact credential | PostgreSQL reported direct digest, size, and state update privileges for the artifact credential. | Actual artifact credentials can reserve and transition only guarded rows through database-owned routines. Tests reject direct inserts and field writes, inaccessible writer tokens, wrong writers, oversized finalization, re-finalization, expired or tombstoned writers, and premature reclamation. |
| 4. Physical schema gate | Dropping `input_uploads_expiry` returned 503 on readiness while a running API acknowledged an upload with 201. | Live app lifetime tests reject reservation and T101 mutation after drift. A drop between durable publication and registration fences finalization and reconciliation. Restoring the index recovers the orphan and resumes admission. |
| 5. Shared admission policy | Two processes with divergent caps produced 201, 503 and 201. | The first committed reservation pins the policy. Two independent live processes show 503 from readiness and new uploads on the mismatched process, with only the authoritative receipt committed. |

Reviewed migration 002 used SQL checksum
`e276b139f41ceb32f6e135fc3768f5df5f88fdff4ab114745cffb92ec7de8da5`.
The corrected SQL checksum is
`16462d60c27b4e2fb0a0e98436d4567ea4e9482cede11d5eee5a7f06d2221981` and
the corrected catalog fingerprint is
`ed24bd507d5a3deae9e2510161c0122b5f4f8a52d1b6ddee334355fb31fd9b94`.
Migrations 000 and 001 retain their accepted bytes. The upgrade test verifies
rollback from a failed 002 and rejection of the reviewed checksum.

The live 1 s deadline tests measured 1.008 s for root traversal, 1.011 s
for staging, 1.011 s for write, 1.008 s for directory fsync, 1.007 s for
completed publication, 1.006 s for verification, and 1.006 s for a read
after response headers. The test allows 450 ms for startup and scheduling
jitter on two CPUs. In each case the syscall gate stayed closed after the
response ended and the health endpoint responded within 400 ms. Releasing
the gate restored the occupied capacity.

The full isolated run exited 0 with 139 passing tests in 104.16 s, including
the reviewed 125 and 14 added remediation cases. Locked dependency sync,
Ruff lint and format, strict mypy, and canonical contract validation each
exited 0. The command log, JUnit, and memory samples are under
`.tmp/t102-docker-full-f034084b/`. The same CPU and memory caps applied.
PostgreSQL peaked at 58.16 MiB and the runner at 256.50 MiB over 43
samples each, for a sum of separate peaks of 314.66 MiB. The live API
streamed 64 MiB in each direction and reached 68,912 KiB peak RSS,
8,436 KiB above readiness. The Windows physical volume had
165,674,110,976 bytes free.

The worker pool bounds abandoned operations and drains them during graceful
shutdown. A kernel syscall can outlive its HTTP deadline and require process
termination. The filesystem trust and crash envelope remain those of
[ADR 0003](../adr/0003-input-artifacts.md).

## Final targeted remediation

On reviewed head `7fe9020972e8e7318ce18b765097e1a8b35e88d9`, both
reviewer probes reproduced against PostgreSQL 17.12. The upload login
confirmed reclamation while the staged file still existed. A live API
returned 409 for an active key with supported media and 415 for the same
key with well-formed unsupported media. The original evidence is in
`.tmp/t102-final-review-probe-results.txt`.

| Finding | Regression evidence |
|---|---|
| Physical reclamation authority | The actual artifact login cannot record reclamation through either transition routine. The aged tombstone, 64 MiB charge and staged bytes survive denied calls. The reconciler removes the exact path and finishes directory fsync before confirming. Unlink, fsync and database confirmation failures retain the charge. Retrying without the fault converges and the next reconciliation is a no-op. The reconciler cannot reserve, finalize, change verified identity or submit jobs. Its guarded routine is migration-owned, uses the catalog search path and denies PUBLIC execution. |
| Credential isolation | The reconciler command requires `MOLECULEFLOW_RECONCILER_DATABASE_DSN`. Supplying only the artifact DSN returns a configuration error. HTTP child processes launch with an explicit environment and a role-filtered synthetic password file. The deployment commands keep the reconciler DSN and password out of the HTTP, submission-only and readiness-only launch environments. |
| Active receipt precedence | Two real HTTP processes hold an active upload while the contender sends supported, unsupported and malformed media. Responses are 409, 409 and 415. A distinct unsupported key and an expired key return 415. Completed exact replay returns 200 and changed media returns 409. The rejected requests preserve receipts and create no replacement charge or file. |

Final migration 002 has SQL checksum
`ee7260f556bf57450b6bb4547757297f98508d7f28759f74ace976971729ccc3`
and catalog fingerprint
`fc4e1ae381b84e14ec2298dd8255d2a34539b4b930a995dc68541a640d96ead0`.
The migrator rejects both obsolete pre-merge 002 checksums. Accepted SQL
files 000 and 001 remain byte-identical. Provision the reconciler role
before upgrading from T101. See [operator setup](development.md#t102-input-storage).

The full locked suite passed **144 tests** in 114.97 s on the isolated
PostgreSQL 17.12 Docker runner. This includes the reviewed 139 and five
new cases. Locked sync, Ruff lint and format, strict mypy, and contract
validation exited 0. The suite retained the migration and readiness checks,
restart and manifest checks, quota races, and live deadline probes.
JUnit, command output, and samples are under
`.tmp/t102-docker-full-c0c8b125/`.

The WSL2 engine reported two CPUs and 3,051,089,920 bytes of visible
memory. PostgreSQL peaked at 51.98 MiB over 46 samples and the runner
peaked at 282.20 MiB over 45 samples. Their separate peaks sum to
334.18 MiB. The live API streamed 64 MiB each way and reached 69,444 KiB
peak RSS, 8,796 KiB above readiness. The physical Windows volume had
164,152,745,984 bytes free.
