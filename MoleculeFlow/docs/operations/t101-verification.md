# T101 durable submission verification

## Scope and compatibility

FR-M1-01 and NFR-M1-01 are exercised by TEST-M1-01. Submission uses the
tenant-scoped static bearer design, a locked PostgreSQL admission transaction,
and the immutable digest in [ADR 0002](../adr/0002-submission-manifest.md).
The write commits the job, canonical manifest bytes, input references, key
and initial JOB_ACCEPTED event together. A replay checks the original request
identity before mutable admission policy. Verified local input bytes use an
immutable storage identity. T102 owns production artifact upload and reads.

The baseline comparison confirmed migration 000 remains byte-identical and
the API v1 request and response schemas retain their original wire shapes.
The only added production dependency is rfc8785 0.1.4. Independent ECMAScript
serialization reproduced the Unicode and numeric vector and the example
submission digest
762f354f2277b23ecbbed6d6b0daab78155b9977b112d60f8aa41faa6825d350.

| Asset | SHA-256 |
|---|---|
| uv.lock | f0fac37bce96c737d45e8999c5ee06d92f972849c0974d5d0eb935327051c6b5 |
| 000_bootstrap.sql | 9e56e4faef518a345904efaedfab15661eddd8e0a0fac974cfa3ea87878a6166 |
| 001_lifecycle.sql | 2276911c55fa49c6aadb5cd076643d08d10c24f9da04200a196cd13fe1e7675b |

## Local verification

Initial implementation revision b546a899d5b67a6770a5573598c4af6f8f7a1607
ran from a Git archive on the Ubuntu 24.04 WSL2 Linux filesystem. It used
CPython 3.12.13, uv 0.11.17 and pinned PostgreSQL 17.12.

| Command | Exit | Result |
|---|---:|---|
| `uv sync --locked --all-groups --no-python-downloads --python /home/adith/.local/share/uv/python/cpython-3.12.13-linux-x86_64-gnu/bin/python3.12` | 0 | Resolved 54, checked 51 installed packages |
| `uv run --no-sync ruff check .` | 0 | Lint passed |
| `uv run --no-sync ruff format --check moleculeflow src scripts tests` | 0 | 13 files formatted |
| `uv run --no-sync mypy` | 0 | 12 source files passed |
| `uv run --no-sync python scripts/validate_contracts.py` | 0 | Contracts, examples, links, traceability and upstream integrity passed |
| `bash scripts/verify_postgres.sh` | 0 | 85 passed in 49.41 s, including 66 M0 and 19 T101 tests |

The initial route test exited 1 on the expected baseline HTTP 404.
The first T101 run exposed a fixture error when Docker rebound its published
port after restart. The fixture now discovers the active port. The final
run observed the following:

- Two independent writer sessions blocked by the tenant lock. Duplicate
  submissions returned 200 and 201. Distinct submissions under a quota of
  one returned 201 and 429. Each race left one job, input, key and event.
- An injected event insertion error left zero jobs, manifests, inputs, keys
  and events. Retrying after removing the test trigger created one of each.
- After a lost successful response, a new API process replayed the original
  job even with the model disabled. A different API process repeated the
  replay after PostgreSQL restarted. A separate connection rehashed the
  persisted manifest bytes and recovered the same digest.
- An injected migration 001 failure left the exact version 000 row and no
  lifecycle schema. Upgrade and rerun succeeded. Dropping a lifecycle column
  returned HTTP 503. The M0 regression suite retained untracked-object,
  ledger-corruption, timeout, serialization and restart checks.

The Windows drive had 170,841,493,504 free bytes. Docker Engine 29.1.3
reported 2 CPUs and 3,051,089,920 bytes. Compose applied a 1 CPU and
512 MiB PostgreSQL limit, with 64 PIDs. Twenty-six running-container Docker
memory samples peaked at **59.43 MiB** with gaps of about 2.04 to 3.70 seconds.
The two standalone API processes reached **60,176 KiB** and **60,056 KiB**
peak RSS. The sum of the separate PostgreSQL and API maxima was approximately
**118.2 MiB**, below the 2 GiB budget for the sampled workload. WSL reported
2,305 MiB available before the run and 2,277 MiB afterward.

Local evidence includes JUnit, PostgreSQL logs, memory samples and exit codes
in `.tmp/t101-1794998333-663/`. The earlier WSL command timeouts were resolved
by launching the verifier under the explicit Ubuntu user.

## Remote verification and review

The unchanged [deterministic CI workflow](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44286863141)
passed on the implementation commit with 85 tests. It retained JUnit and
PostgreSQL diagnostics. The [automatic Gemini review](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44286863136)
failed on a 120-second inference connection timeout before producing findings.
PR-Agent remains advisory. See [PR #7](https://github.com/Adithya-1508/MoleculeFlow/pull/7)
for the final head checks.

## Independent review remediation

Reviewed head 88d7b56a595e4385fa8cc3336475995f074d8702.

**Early admission quota enforcement.** The pre-fix PostgreSQL run exited
1 with three expected failures and four passing tests. A new key at the
tenant limit returned 429 and a new key at the global limit returned 503.
Each request acquired one shared verification slot and called the byte
verifier once. Two quota-exhausted requests also entered verification
together under test-controlled coordination.

The corrected path resolves replay and conflict first. Both database
transactions apply the same tenant and global capacity check. The final
transaction holds the tenant and global admission locks for its
authoritative recheck. Preliminary work exits its transaction before hashing.
In the corrected targeted run, all seven cases passed. Tenant and global
exhaustion both made zero slot acquisitions and verifier calls. Exact replay
returned 200 and changed reuse returned 409 even at capacity. An eligible
tenant returned 201 while the exhausted tenant's verification gate remained
closed. Barriers brought both contenders to verification before either
could persist. The replay, tenant-capacity and cross-tenant global-capacity
races returned [200, 201], [201, 429] and [201, 503] respectively. Each race
left one job, one input, one key and one initial event.

**Readiness credential isolation.** The synthetic probe ran both launch
blocks from the development guide. Before the correction it exited 1 and
reported the submission password variable in the readiness child and raw
database password variables in the migration child. The guide now loads
private values in subshells and launches each child with an allowlisted
environment and its intended DSN. The same network-disabled probe exited 0
for both corrected commands. It checked synthetic values and printed only
the role and variable names.

The targeted commands were `& ./.tmp/run-t101-docker.ps1 -Phase red`
and `& ./.tmp/run-t101-docker.ps1 -Phase green`. Each selected the seven
quota, concurrency and original-resolution cases. Local JUnit and command
output are under `.tmp/t101-docker-red-9089a1df/` and
`.tmp/t101-docker-green-69c6dc4f/`.

The full locked run used `& ./.tmp/run-t101-docker.ps1 -Phase full`.
Because the Ubuntu command endpoint timed out, the run used an isolated
Linux runner on the same Docker Desktop WSL2 engine. It used a real
PostgreSQL 17.12 Compose service and restarted that container for the
restart cases. The repository harness and GitHub Actions configuration
were preserved.

| Command | Exit | Result |
|---|---:|---|
| `uv sync --locked --all-groups --no-python-downloads --python /usr/local/bin/python3.12` | 0 | CPython 3.12.13, uv 0.11.17, 51 installed packages checked |
| `uv run --no-sync ruff check .` | 0 | Lint passed |
| `uv run --no-sync ruff format --check moleculeflow src scripts tests` | 0 | 13 files formatted |
| `uv run --no-sync mypy` | 0 | 12 source files passed |
| `uv run --no-sync python scripts/validate_contracts.py` | 0 | Canonical contracts, examples, links and traceability passed |
| `timeout --kill-after=10s 180s uv run --no-sync pytest -s -ra --junitxml=/evidence/check-results.xml` | 0 | 89 passed in 88.70 s, including 66 M0 and 23 T101 cases |

Rollback, replay and restart passed in the full run. Docker Engine 29.1.3
reported two CPUs and 3,051,089,920 bytes under the 3 GiB WSL2 cap.
PostgreSQL was capped at 512 MiB and the disposable runner at 768 MiB.
Their sampled maxima were 49.83 MiB across 46 samples and 263 MiB across
44 samples respectively. The separate maxima sum to 312.83 MiB under the
2 GiB service budget. The runner measurement includes both the pytest process
and the API processes launched for restart testing. Windows reported
176,405,266,432 free bytes at readback. See
`.tmp/t101-docker-full-e46dedc3/` for the local JUnit, commands and samples.

## Acceptance boundary

T101 is ready for owner acceptance. Production submission remains limited to
an operator-provisioned mock model and trusted, durably registered inputs.
Production uploads and retrieval belong to T102. Job reads and cancellation
remain open in T103. The durability claim covers crash and restart on working
local storage. A deployment upgrade from an existing volume requires the
[submission role setup](development.md#t101-durable-submission).
