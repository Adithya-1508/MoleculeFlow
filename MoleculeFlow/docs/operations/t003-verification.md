# T003 PostgreSQL foundation verification

**Scope.** FR-M0-03 and NFR-M0-03 under TEST-M0-03. T003 provides PostgreSQL
17, transactional migration 000 and the `/healthz` and `/readyz` endpoints.
Migration 001 and job persistence begin in M1.

**Baseline.** The branch `feat/t003-postgres-foundation` started from
`8027227b432236ac9ff9c6c5e07e104310b4059f`. The post-merge `checks` job
132868108766 succeeded in 29 seconds on the `push` event to main.
[Main workflow run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43732586798)

## Implementation

The local Compose profile pins `postgres:17.12-bookworm` to the Linux amd64
manifest `sha256:99d1a998c76487d3abb48b141505bda5dcf8089c0c4cd7be40f75de314fa32f0`.
PostgreSQL reported `17.12 (Debian 17.12-1.pgdg12+1)`. The service uses a
named volume, a loopback port, SCRAM host authentication and a separate
readiness login. Its limits are one CPU, 512 MiB, 64 PIDs, 20 database
connections and four PostgreSQL background worker processes. Shared
buffers are 64 MiB and work memory is 2 MiB.

Migration 000 ships with SHA-256
`9e56e4faef518a345904efaedfab15661eddd8e0a0fac974cfa3ea87878a6166`.
The runner verifies the shipped bytes, takes a transaction-scoped
exclusive advisory lock in READ COMMITTED and inspects state after
locking. Bootstrap DDL and insertion of ledger row 0 commit together.
Readiness acquires the matching shared lock without waiting and rejects
incompatible catalog structure, versions, checksums or dependencies. The
API takes the connection from a two-connection async pool with a bounded
queue. The local artifact check is enabled when an artifact root is configured.

## Dependencies

| Locked package | Group and purpose | Installed license metadata |
| --- | --- | --- |
| psycopg 3.3.9 | Runtime PostgreSQL driver | LGPL-3.0-only |
| psycopg-binary 3.3.9 | Runtime extra providing libpq 18.6 on Linux amd64 | LGPL-3.0-only |
| psycopg-pool 3.3.3 | Runtime extra providing the bounded async pool | LGPL-3.0-only |
| FastAPI 0.163.1 | Runtime contract-owned HTTP endpoints, as approved in the foundation plan | MIT |
| Uvicorn 0.54.0 | Runtime ASGI server for the documented local entry point | BSD-3-Clause |
| HTTPX 0.28.1 | Development-only transport for FastAPI's test client | BSD-3-Clause |

OSV returned no advisories for these locked versions or for the queried
versions of Starlette, h11, AnyIO and httpcore on 2026-11-16. This lookup
covers the queried PyPI packages. [OSV API](https://google.github.io/osv.dev/)
The Starlette test client emits a deprecation warning for the HTTPX
transport. The locked client executed the acceptance tests successfully.

The `uv.lock` SHA-256 is
`871e5ec0da2bfe4360cfdc0a67c9362146db3c0baf2790fd3d4d47858252a7f0`.
Both clean Linux installations used CPython 3.12.13 and uv 0.11.17 and
produced identical installed version inventories. The missing-lock and
unsupported CPython 3.12.3 cases both exited 2.

## Independent review

One `gemini-3.8-flash-low` Antigravity CLI consultation ran against an
isolated snapshot with deny rules for commands, writes, MCP, web and
credential paths. It exited 0 after 48.32 seconds wall time and reported
31.68 seconds internally, 34,297 input tokens, 82 output tokens and zero
cache-read tokens. The read-only settings denied a file read and AGY
returned an empty response. Codex reviewed the change directly. The
consultation was limited to one attempt.

The direct review identified two false-ready cases. A complete ledger
with an extra relation in the metadata schema or an unvalidated
constraint returned HTTP 200. Two focused tests reproduced the failures.
The shared catalog validation now rejects both conditions.

## Local acceptance

The final Ubuntu 24.04.5 WSL2 run passed **44 tests** in 54.40 seconds,
including 11 settings, 16 contract and 17 PostgreSQL integration cases.
The canonical validator, Ruff lint and formatting, strict mypy and Bash
syntax checks exited zero. The suite used Docker Desktop 4.55.0, Engine
29.1.3 and Compose 2.40.3-desktop.1.

- A separate session observed the rollback of the schema and ledger after
  an injected division-by-zero error. The subsequent bootstrap succeeded.
- In the race, `pg_blocking_pids` showed PID 541 waiting on PID 540.
  The first runner committed the bootstrap. The second found it already
  applied. Reruns preserved the same checksum and applied timestamp.
- Readiness rejected missing, partial, modified and unsupported metadata,
  unhealthy storage, and migration or table locks. The healthy ledger and
  dependencies returned HTTP 200. The independent Uvicorn smoke also
  confirmed HTTP 503 before migration and HTTP 200 after it, with two
  successful CLI reruns.
- After Compose restarted PostgreSQL, the test found the same ledger
  row, timestamp and sentinel. Readiness returned HTTP 200. The
  persistence test passed again in a second isolated Compose project.
  Both named volumes were retained after teardown.

PostgreSQL was the sole Compose service. Its sampled peak was **73.06 MiB**
over 33 snapshots in the full run. The reproduction peaked at 28.40 MiB
over 10 snapshots. Docker stats took each snapshot followed by a one-second
pause. Observed intervals were 1.16–3.66 seconds in the full run and
1.92–4.45 seconds in the reproduction. Both runs met the 2 GiB service
budget at this sampling resolution.

The WSL allocation was 3 GiB with two logical CPUs and 2 GiB swap. The
full run began with 2253 MiB available and 2 MiB swap in use. After the
reproduction, WSL had 2230 MiB available and 6 MiB swap in use. The
physical Windows drive had 170,370,609,152 bytes free (158.67 GiB) at
the start and 170,023,346,176 bytes at the end. Observed Windows free RAM
was 873,396 KiB at the start and 525,564 KiB at the end.

The [WSL2 command transcript](t003-linux-output.txt) includes exit codes,
dependency inventories, readiness timings, ledger and sentinel values, and
the CLI smoke. The [Compose transcript](t003-postgres-output.txt) includes
the PostgreSQL logs, restart, resource limits and individual memory samples.

## Pull request verification

[PR #3](https://github.com/Adithya-1508/MoleculeFlow/pull/3) targets
`main` from `feat/t003-postgres-foundation`. The implementation run
43873456276 was triggered by `pull_request` for head
`dd9ac8906e721d9433722e66f8d110e491125bbe`. Checkout recorded the tested
merge commit `ce4ef529c821921056189e79840c6ca8e4cc2108`.
[GitHub Actions run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43873456276)

Job `checks` (133320303475) succeeded. The locked install, Ruff lint
and formatting, strict mypy, PostgreSQL startup and restart, suite,
teardown, and both artifact uploads succeeded. The downloaded JUnit
report showed 44 passed with zero failures, errors or skips, including
all 17 PostgreSQL integration tests. The retained artifacts are
`check-results` (14228283958) and `postgres-diagnostics` (14228254009).
The PR records the workflow result for its final head. Owner approval
is pending.

## Independent review remediation

The independent Codex review returned **REQUEST CHANGES** against PR #3
head `3fd4a354c8c120be18b71b2a1f319badba033875`. Its three P2 findings
were reproduced on real PostgreSQL before changing the implementation.

- **A. Ledger rewrite rules.** `ON DELETE DO INSTEAD NOTHING` suppressed
  deletion while readiness returned HTTP 200. Trigger, inactive policy and
  forced row-security drift also returned 200. The shared migration and
  readiness fingerprint now checks the actual `pg_rewrite`, `pg_trigger`
  and `pg_policy` rows and both row-security flags. Both read paths retain
  their advisory lock and ledger validation order.
- **B. Untracked objects.** The old runner applied migration 000 after
  creation of a table in `public`. The same defect reproduced with a
  schema, routine, domain and extension. The runner now checks persistent
  namespace, relation, routine, type and extension catalogs under the
  exclusive advisory lock before applying 000. A rejected bootstrap
  leaves the metadata schema absent. An already validated ledger still
  allows the persistence sentinel and unchanged migration reruns.
- **C. DSN diagnostics.** The old pool logged a malformed DSN containing
  a synthetic credential. The application now checks DSN syntax with
  `psycopg.conninfo.conninfo_to_dict` before constructing the pool. On
  failure, process liveness remains available and readiness reports the
  safe configuration category with HTTP 503. The regression captures
  application and driver logs, exception diagnostics and the HTTP body.
  It found the synthetic credential on the old code. The driver and pool
  logging paths were inspected directly. Existing PostgreSQL diagnostics
  remain enabled. [Psycopg conninfo documentation](https://www.psycopg.org/psycopg3/docs/api/conninfo.html)

The pinned PostgreSQL 17.12 image had namespace OIDs 11, 99, 2200 and
13219 for `pg_catalog`, `pg_toast`, `public` and `information_schema`.
The stock `plpgsql` extension had OID 13569. The maximum baseline relation,
routine and type OIDs were 13565, 13572 and 13567. The guard uses the
documented normal allocation floor of 16384 and excludes PostgreSQL
session-temporary namespaces. [PostgreSQL initial catalog data](https://www.postgresql.org/docs/17/system-catalog-initial-data.html)

The focused RED run selected 11 cases and exited 1 with 10 failures.
The outer deadline cleanup case passed with the original exception
handling. The final regression expires the actual timeout after the
shared advisory lock has been acquired. It verifies the 503 response,
an idle backend, exclusive lock acquisition from another session,
propagation of external cancellation, and subsequent successful readiness.

### Remediated local acceptance

The focused GREEN run passed all 11 cases in 13.52 seconds. The full M0
run passed **55 tests** in 51.00 seconds with no failures, errors or
skips. It included 11 settings, 16 contract and 28 PostgreSQL integration
cases. Locked sync, canonical validation, Ruff lint and formatting, and
strict mypy exited zero. The migration SQL and dependency lock hashes
matched the original T003 artifacts.

The full run still proved transaction rollback and observed runner PID
510 blocked by PID 509. The runner applied 000 once, and repeat runs
preserved its checksum and timestamp. Restart preserved the test sentinel
and ledger with HTTP 200 after startup. A fresh isolated Compose project
reproduced persistence. All verification containers were torn down and
their named volumes retained.

The WSL2 runs used PostgreSQL 17.12 on the original digest and Docker
Engine 29.1.3. The full run recorded a **46.45 MiB** peak over 27 Docker
stats samples at observed intervals of 1.11–3.15 seconds. The focused
and reproduction peaks were 44.16 MiB and 43.34 MiB. PostgreSQL was the only
Compose service and remained below the 2 GiB service budget at this
sampling resolution. The Windows drive had 169,134,469,120 bytes free
at the start. [Remediation command transcript and samples](t003-remediation-output.txt)

## Final bootstrap integrity remediation

Follow-up review at `d98cf08479ca4785f3c530deb344ad98756747c1` identified
two omissions in the initial empty-database guard, a user-created public
collation and a three-byte large object.

A live catalog probe on the pinned PostgreSQL 17.12 image identified 36
OID-bearing database-local system catalogs. The probe found one
`pg_depend` row for the collation and zero for the large object, a cast
between pinned types, and a foreign-data wrapper. PostgreSQL omits
dependencies on pinned objects. [PostgreSQL dependency catalog](https://www.postgresql.org/docs/17/catalog-pg-depend.html)

In the RED run, the collation, three-byte large object and explicitly
assigned large object at OID 42 each allowed migration 000 to commit.
All three left metadata present and returned HTTP 200. The focused
command exited 1 with three failures.

The initial bootstrap guard now inventories the built-in, OID-bearing
database-local catalog tables and checks their user-allocated rows.
This covers namespace objects, relation-attached objects, routines and
types, extension members, casts and operators, access methods, foreign
data, text search, publications and default privileges. Rows in catalogs
keyed by a parent object are represented by that parent's catalog entry.
The guard separately checks large-object metadata at every OID and checks
the shared subscription catalog for the target database. PostgreSQL
assigns normal object OIDs from 16384 on this profile.
[PostgreSQL catalog overview](https://www.postgresql.org/docs/17/catalogs-overview.html)
[Initial catalog data](https://www.postgresql.org/docs/17/system-catalog-initial-data.html)
[Large-object metadata](https://www.postgresql.org/docs/17/catalog-pg-largeobject-metadata.html)

Temporary namespaces and the objects they own are excluded by following
catalog dependencies from those namespaces. The traversal follows
namespace membership and ownership of dependent objects. An ordinary
reference to a temporary object does not make a persistent object
temporary. The inventory and probes run after the exclusive migration
advisory lock and before applying 000. The existing ledger path still
validates migration reruns independently of database contents.

Scope is the stock PostgreSQL 17.12 image and its initdb catalog
baseline. Cluster-level state such as roles, tablespaces and replication
slots, changes to preloaded objects or settings, and direct catalog
edits or binary-upgrade OID assignment lie outside this object-presence
check.

### Final local acceptance

The WSL2 suite passed **66 tests** in 74.52 seconds with zero failures,
errors or skips. The collation and both large-object cases were rejected
before creating metadata and returned HTTP 503. The same result held
for the five previously covered categories, casts, foreign-data wrappers,
access methods, publications, text search configurations, default
privileges and database subscriptions. The stock database bootstrapped
successfully. A live temporary table, identity sequence, defaults,
constraints, index and view in another session survived bootstrap and
readiness returned HTTP 200.

The locked install, canonical contract validator, Ruff lint and format
checks, and strict mypy exited zero. Migration 000 and `uv.lock` matched
their previous SHA-256 hashes. Rollback, concurrent runners, checksum and
credential regressions, and restart persistence passed in the full run.

Restart persistence also passed in a second isolated Compose project.
Both projects retained their named volumes. Docker stats sampled a
**51.51 MiB** peak in the full run over 42 snapshots at observed intervals
of 1.19–12.15 seconds. The reproduction peaked at 44.35 MiB over 17
snapshots. Both were below the 2 GiB budget at the sampled resolution.
The Windows drive had 173,985,124,352 bytes free before verification.
[Commands, exit codes and resource samples](t003-bootstrap-integrity-output.txt)
