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

Final implementation revision b546a899d5b67a6770a5573598c4af6f8f7a1607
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

## Acceptance boundary

T101 is ready for owner acceptance. Production submission remains limited to
an operator-provisioned mock model and trusted, durably registered inputs.
Production uploads and retrieval belong to T102. Job reads and cancellation
remain open in T103. The durability claim covers crash and restart on working
local storage. A deployment upgrade from an existing volume requires the
[submission role setup](development.md#t101-durable-submission).
