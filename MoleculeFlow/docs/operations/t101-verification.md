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

## Local observations

On Ubuntu 24.04 WSL2, uv 0.11.17 and CPython 3.12.13 passed the locked sync
with the explicit managed interpreter path. On Windows the locked sync,
Ruff lint, Ruff formatting, strict mypy and
`python scripts/validate_contracts.py` each exited 0 in the locked environment.
`python -m pytest -q tests/unit tests/contract` exited 0 with 37 passing.

The first `bash scripts/verify_postgres.sh tests/integration/test_submission.py
-k route` run exited 1 on the expected baseline HTTP 404. The subsequent
`bash scripts/verify_postgres.sh -m m1` run against pinned PostgreSQL 17.12
exited 1 with 17 passing, 66 deselected and one fixture setup error. The
restart changed Docker's published port. The fixture was corrected to discover
the current port. Before that setup error, the run observed:

- Two independent writer sessions blocked by the tenant lock. Duplicate
  submissions returned 200 and 201. Distinct submissions under a quota of
  one returned 201 and 429. Each race left one job, input, key and event.
- An injected event insertion error left zero jobs, manifests, inputs, keys
  and events. Retrying after removing the test trigger created one of each.
- After a lost successful response, PostgreSQL restarted and replay through
  a new API application returned the original job ID and matching digest.
  A separate connection rehashed the persisted manifest bytes.

The Windows drive had 170,841,493,504 free bytes. Docker Engine 29.1.3
reported 2 CPUs and 3,051,089,920 bytes. Compose applied a 1 CPU and
512 MiB PostgreSQL limit, with 64 PIDs. Twelve running-container Docker memory
samples during the first T101 run peaked at **59.47 MiB**. Sampling gaps for
those observations were about 2.07 to 3.27 seconds. PostgreSQL was the sole
Compose service. The local evidence is in
`.tmp/moleculeflow-t003-1794996291-12223/`. The Ubuntu command endpoint later
returned Wsl/Service/0x8007274c during full-suite attempts. See the pull
request checks for the final suite and separate API process measurements.

## Acceptance boundary

The deterministic GitHub Actions gate runs all normal pytest tests with real
PostgreSQL and retains its JUnit and diagnostic artifacts. Gemini PR-Agent
review is advisory. T101 remains subject to owner acceptance. The M1 upload,
retrieval and job lifecycle tasks remain open.
