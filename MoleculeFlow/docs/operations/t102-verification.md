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
