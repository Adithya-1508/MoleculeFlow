# T103 verification

Local verification passed on 2026-11-20 from the T103 working tree based on
`2581cf5c7cbd1359d1be6ecba20dc64aaa0a00c2`. The owner accepted T102 and
[PR #8](https://github.com/Adithya-1508/MoleculeFlow/pull/8) merged at that
revision. The [post-merge deterministic run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44345979809)
passed for that revision. The owner accepted T103 after independent review.
[PR #9](https://github.com/Adithya-1508/MoleculeFlow/pull/9) merged at
`184d8c22194cfdee7fce3617ee28a6538c2c9de6`, and the [post-merge deterministic run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44731509614)
passed 173 tests.

## Targeted review remediation

The independent review covered `2bbdf060a43f2a63e93fbbc08090fb561f4535b9`
in [PR #9](https://github.com/Adithya-1508/MoleculeFlow/pull/9). The following
results use disposable PostgreSQL 17.12 on native WSL2 ext4. The test cases
are in [test_submission.py](../../tests/integration/test_submission.py).

| Finding | Reviewed implementation | Corrected implementation |
| --- | --- | --- |
| P2 migration coordination | The HTTP request returned 503 while a separate session held the exclusive migration lock. A direct call from the real submission login still returned CANCELLED and committed lifecycle changes. | The routine takes the same shared lock before the tenant row and fails immediately with SQLSTATE 55P03 on contention. The live HTTP request still returns canonical 503. State, fence, terminal timestamp, key expiry and event counts stay unchanged until release. Cancellation then succeeds, and replay preserves one cancellation event and the original expiry. |
| P2 complete ACL | Readiness returned 200 for unexpected direct EXECUTE, a new grantee with a grant option, and a grant option on the submission role. The reviewed code already rejected PUBLIC. | The exact function signature and full expanded ACL require two owner-issued EXECUTE grants with the expected grantees and grant-option flags. Each drift fixture makes migration rerun, live readiness, job reads and cancellation fail closed. The cancellation snapshot stays unchanged and normal operation resumes after cleanup. |
| P2 membership paths | Actual logins confirmed inherited authority, direct SET ROLE-only authority, indirect SET ROLE and SET ROLE to an intermediate role that inherits submission privileges. Readiness returned 200 for each. | The validator checks PostgreSQL role OIDs and USAGE/SET reachability across login roles, preserving the trusted function owner and superuser boundary. Actual logins proved each injected path and live readiness rejected it with 503. Temporary test roles and memberships were removed after each case. |
| P2 default grants and migration integrity | Migration 003 applied with an unexpected schema default function grant. | Unsafe defaults prevent 003 from committing. The ledger stays at 002, the new function and index are absent, and the default grant remains for operator correction. Cleanup permits a clean upgrade and idempotent rerun. Both the migrator and live readiness reject the obsolete ledger checksum. |

`bash scripts/verify_postgres.sh -k t103_review` exited 1 against the
reviewed implementation with ten failing assertions and the existing
PUBLIC guard passing (33.03 s). It exited 0 with all 11 cases passing on
the correction (23.82 s). The reviewed and corrected logs, JUnit and
PostgreSQL diagnostics are retained in `.tmp/t103-native-CcbTCC/` and
`.tmp/t103-native-s8jEIE/`, respectively.

The separate `bash scripts/verify_postgres.sh -k 'not t103_review'` run
exited 0 with all 162 previously passing cases in 144.02 s. Both green
runs had zero failures and skips among selected cases. Locked dependency
sync, Ruff lint and format, strict mypy and canonical contract validation
exited 0. Regression logs, restart evidence, JUnit and memory samples are
retained in `.tmp/t103-native-I9hjvm/`.

Docker Desktop reported two CPUs and 3,051,085,824 bytes visible under
the configured 3 GiB WSL2 cap. PostgreSQL remained capped at one CPU
and 512 MiB. The 162-case run observed a 62.54 MiB PostgreSQL peak over
67 samples and 73,428 KiB peak live API RSS across 13 process observations.
Their separate peaks sum to 134.25 MiB under the 2 GiB service budget.
The targeted run observed 62.06 MiB PostgreSQL peak across 13 samples and
served its live HTTP fixtures inside the test process. The figures report
service samples and include no aggregate pytest or WSL host memory.
Physical Windows disk had 163,059,437,568 bytes free at readback and the
native WSL filesystem had 1,022,647,566,336 bytes free before the regression run.

The corrected migration 003 SQL SHA-256 is
`5d807fc1ecd15a9ffcd08ab275eb8e52f1c701742574b6bf6a2a7456463857f2`.
Its PostgreSQL 17.12 catalog fingerprint is
`b7265db9062cd53c5406b71cd8d2242800dc8406f50bc40b90e33336a1a8b20d`.
Migrations 000–002 remain byte-identical to accepted main.

## Commands and environment

| Command from `MoleculeFlow/` | Exit | Result |
| --- | ---: | --- |
| `uv sync --locked --all-groups --no-python-downloads --python 3.12.13` | 0 | uv 0.11.17 and CPython 3.12.13 |
| `uv run --no-sync ruff check .` | 0 | Lint passed |
| `uv run --no-sync ruff format --check moleculeflow scripts src tests` | 0 | 19 files formatted |
| `uv run --no-sync mypy` | 0 | Strict typing passed across 18 source files |
| `uv run --no-sync python scripts/validate_contracts.py` | 0 | Contracts, examples, links, traceability and pinned upstream files validated |
| `bash scripts/verify_postgres.sh -k t103` | 0 | 18 passed in 28.73 s |
| `bash scripts/verify_postgres.sh` | 0 | 162 passed in 164.57 s, comprising 144 baseline and 18 T103 cases, with zero skips or failures |
| `git diff 2581cf5c7cbd1359d1be6ecba20dc64aaa0a00c2 --exit-code -- migrations/000_bootstrap.sql migrations/001_lifecycle.sql migrations/002_input_uploads.sql` | 0 | Accepted migrations were byte-identical |

The four pre-implementation route tests first failed at the expected 404
or 405. The first full run from the Windows-mounted WSL source path hit
the harness deadline (exit 124). The successful rerun used the native
WSL2 ext4 filesystem with the same test timeout and repository harness.
The passing run reported one Starlette test-client deprecation warning.
Commands, JUnit XML, PostgreSQL logs and samples are retained in
`.tmp/t103-native-SL1ftp/`. Focused logs and JUnit are in
`.tmp/t103-focused.txt` and `.tmp/t103-focused-results.xml`.

Docker Desktop Linux engine 29.1.3 reported 2 CPUs and 3,051,085,824
bytes visible under the configured 3 GiB WSL2 cap. PostgreSQL used the
pinned 17.12 Debian image, with a one-CPU cap, 512 MiB memory limit,
20 maximum connections, and 64 MiB shared buffers. PostgreSQL peaked at
61.99 MiB over 78 samples. The highest live API RSS was 74,176 KiB over
13 process observations, including the inherited 64 MiB streaming check.
The T103 quickstart alone peaked at 72,440 KiB API RSS. The sum of the
PostgreSQL and overall API peaks was 134.43 MiB against the 2 GiB budget.
The Windows physical volume had 167,205,814,272 free bytes at final
readback and the WSL test filesystem had 1,022,852,681,728 bytes free
before the run.

## Requirement evidence

| Requirement | Observed evidence |
| --- | --- |
| FR-M1-03 job inspection and model discovery | The live quickstart discovered the enabled mock, uploaded bytes, submitted, resolved Location, validated the Job response, and read the job after API and PostgreSQL restart. The manifest bytes independently hashed to the original digest and the input remained readable and referenced. Malformed enabled metadata returned 503 and disabling the malformed model removed it from the enabled list. |
| NFR-M1-03 tenant isolation and stable pages | Missing, malformed and cross-tenant job IDs returned generic 404. The page fixture checked default 50, limits 1 and 200, invalid limits and state, a 202-job traversal, tied timestamps and a one-microsecond separation. A concurrent submission ahead of the anchor appeared only in a new walk. Malformed, tampered, oversized, expired, incompatible and cross-tenant cursors returned 400. State binding, page-size changes, fixed expiry, missing and invalid keys, and continuation after restart were exercised. |
| FR-M1-03 queued cancellation | QUEUED changed to CANCELLED. Replay returned the same record. SUCCEEDED, FAILED, RUNNING and RETRY_WAIT returned 409. The transaction persisted sequence 1 JOB_ACCEPTED and sequence 2 JOB_CANCELLED with TENANT_CANCELLED, authenticated tenant metadata and the terminal timestamp. The retention deadline equaled terminal time plus 24 hours and input identity and digest were preserved. |
| TEST-M1-03 race, rollback and replay | PostgreSQL reported two blocked writer sessions via `pg_blocking_pids` in each race fixture. In cancel vs cancel both returned 200, active count was zero and one cancellation event existed. In cancel vs submit under a one-job quota, the replacement committed as 201 and active count was one. A parallel read saw QUEUED before commit and CANCELLED afterward. Failure while inserting the event rolled back the job change and key extension. A deliberately dropped success response replayed as 200 with one event. The live restart retained both events and the extended expiry. |
| TEST-M1-03 integrity and availability | Actual artifact and reconciler logins were denied execution and the submission login was denied direct job updates. Readiness and the job paths returned 503 after dropping the tenant index or granting public execute. The unavailable database returned 503 in 1.006 s. An injected failure after migration 003 DDL left the validated 002 prefix and no routine. Retrying applied 003 and rerunning left the ledger unchanged. |

The unfiltered keyset probe used an index-only scan on
`jobs_tenant_listing`. A separate PostgreSQL 17.12
`EXPLAIN (ANALYZE, BUFFERS)` on a synthetic 20,000-job tenant compared
the rare FAILED filter with and without the new index. Before, PostgreSQL
performed a sequential scan, discarded 19,999 rows, touched 770 shared
buffers and executed in 2.660 ms. With the new index, it used the tenant,
state and keyset boundary as index conditions, touched four shared buffers
and executed in 0.212 ms. These are fixture observations.

The now-obsolete reviewed migration 003 used SQL SHA-256
`7aff7e21a9d5a29964081fb07d673cf21a6b16990efe87299452d75f8ed3f0cb`
and catalog fingerprint
`7ba52488911e757bd54502085be10a0996b4753a0e41500cf9e9a5c253d8c03e`
on the pinned engine. See [ADR 0004](../adr/0004-job-query-cancellation.md)
for operator key changes, mutable state-filter membership, catalog metadata
correction and the deployment rollback boundary.
