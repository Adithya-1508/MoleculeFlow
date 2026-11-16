# M0 foundation acceptance

**Technical verdict: PASS.** Assessed 2026-11-16 against `main` at
`142f0738edf204f7a383d35ef979ec92427e642c`. The v0.1.0 foundation candidate
awaits owner sign-off and merge of the acceptance PR before tagging or release.
[Merged implementation PR #3](https://github.com/Adithya-1508/MoleculeFlow/pull/3)

## Acceptance gates

| Gate | Result | Evidence |
| --- | --- | --- |
| A01 ratification | Pass | Owner approved constitution v0.3.0 on 2026-11-15, including the C2 renewal clarification, ADRs D01–D02, the CPU-only budget, pinned Spec Kit and Apache-2.0. [A01 record](../architecture/decisions.md#a01-record) |
| T001 / TEST-M0-01, FR-M0-01 | Pass | Two clean Linux installs produced identical version inventories. The T003 dependency refresh repeated the comparison with CPython 3.12.13 and uv 0.11.17. [T001](t001-verification.md), [T003](t003-verification.md#dependencies) |
| NFR-M0-01 | Pass | The missing lockfile and explicitly unsupported CPython 3.12.3 each returned exit 2. The 11 settings tests covered defaults and bounded inputs. The accepted lockfile SHA-256 is `871e5ec0da2bfe4360cfdc0a67c9362146db3c0baf2790fd3d4d47858252a7f0`. [T001](t001-verification.md), [T003](t003-verification.md#dependencies) |
| T002 / TEST-M0-02, FR-M0-02 and NFR-M0-02 | Pass | OpenAPI 3.1, Draft 2020-12 schemas, local references, format-checked fixtures, traceability and upstream integrity passed. An intentional dangling reference exited 1 with file, location and target. Regression tests cover invalid examples and malformed schema keywords. [T002](t002-verification.md#local-results) |
| T003 / TEST-M0-03, FR-M0-03 | Pass | A Compose PostgreSQL restart preserved the version 0 ledger row, checksum, applied timestamp and test sentinel. HTTP readiness recovered to 200. A second isolated Compose project reproduced persistence. [WSL2 transcript](t003-bootstrap-integrity-output.txt) |
| NFR-M0-03 and readiness | Pass | `/healthz` checks process liveness. `/readyz` checks connectivity, the exact supported version and SHA-256, ledger structure and configured artifact storage. Missing, partial, altered, locked and unsupported state returned 503. Valid state returned 200. Diagnostics handled malformed DSNs without exposing the synthetic credential. [T003](t003-verification.md), [WSL2 transcript](t003-bootstrap-integrity-output.txt) |
| Transactional migration, rollback and concurrent runners | Pass | A READ COMMITTED transaction takes the exclusive advisory lock before checking state. DDL and the version 0 row commit atomically. Injected failure rolled back both. A second PostgreSQL session waited on the first and observed the committed bootstrap. Reruns preserved the original row and timestamp. The SQL SHA-256 is `9e56e4faef518a345904efaedfab15661eddd8e0a0fac974cfa3ea87878a6166`. [T003](t003-verification.md), [WSL2 transcript](t003-bootstrap-integrity-output.txt) |
| Local resource budget | Pass | Ubuntu 24.04.5 WSL2 on the declared 8 GB Windows host used a 3 GiB WSL2 cap. The final run started with 173,985,124,352 bytes free on the physical drive, above the 10 GiB floor. PostgreSQL 17.12 was the sole Compose service and peaked at 51.51 MiB across 42 samples roughly 1.19–12.15 seconds apart, below the 2 GiB budget at that sampling resolution. The HTTP tests used the pytest process. [Host baseline](t001-verification.md#windows-setup-and-checks), [final samples](t003-bootstrap-integrity-output.txt) |
| Post-merge CI | Pass | GitHub Actions run `43912960138` was triggered by a push to `main` at the accepted SHA. The Ubuntu 24.04 `checks` job `133459470813` passed locked sync, Ruff lint and format, mypy and `bash scripts/verify_postgres.sh`. Pytest reported 66 passed in 15.98 s with one Starlette test-client deprecation warning. Both uploads succeeded (`check-results` ID `14247504034`, `postgres-diagnostics` ID `14247469189`). [Run and retained artifacts](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43912960138) |

## Constitution v0.3.0

| Principle | M0 assessment |
| --- | --- |
| C1 Durable acknowledgment | M0 establishes atomic bootstrap and restart persistence for the migration ledger. Committed job acknowledgments, verified input references and ambiguous-response tests enter with M1. |
| C2 Explicit transitions | M0 tests transaction boundaries and post-lock state checks with real PostgreSQL sessions. Lifecycle mutations, atomic audit events and lease fencing remain gates for their owning milestones. |
| C3 One publication | Publication and its retry, stale-owner and interrupted-upload tests apply when execution and result publication are implemented. |
| C4 Contracts before implementation | Pass. Reviewed shared contracts govern the implemented health routes. CI checks contract and traceability integrity and tests both health response classes. |
| C5 Resource and data boundaries | Pass for M0. Settings, PostgreSQL and pool capacity are bounded, the Compose port binds to loopback, readiness uses a separate login and invalid DSN diagnostics are safe. Tenant, worker, upload and device controls apply with those features. |
| C6 Reproducibility with scope | M0 toolchain reproducibility is verified. Execution provenance and adapter-specific reproducibility apply with execution. |
| C7 Operability and evidence | Pass for M0. Retained transcripts and CI artifacts record commands, environment, outcomes and sampled resource use. Readiness reports safe categories. Lifecycle correlation and benchmark evidence apply with those features. |
| C8 Minimum operating complexity | Pass for M0. One Python codebase and a single PostgreSQL Compose service fit the measured CPU-only profile. |

See the [ratified constitution](../../.specify/memory/constitution.md),
[M0 requirements](../../specs/001-foundation/spec.md) and
[traceability matrix](../../TRACEABILITY.md).

## Independent review dispositions

- T002 review added a canonical CLI regression and a referenced UUID example format regression. The malformed `$defs` follow-up now reports a schema diagnostic. [T002 review evidence](t002-verification.md#harness-and-publication)
- T003 review findings were reproduced and corrected. Catalog checks reject unexpected relations, unvalidated constraints, ledger rewrite rules, triggers, policies and row-security drift. Bootstrap rejects untracked persistent objects, including the follow-up collation and large-object cases. Malformed DSN diagnostics are sanitized. Tests also verify readiness timeout cleanup and subsequent lock acquisition. The persistent-object check is scoped to the pinned stock PostgreSQL 17.12 baseline. [T003 review and regression evidence](t003-verification.md#independent-review-remediation)
- The architecture review retains design dispositions and implementation gates for later milestones. The merged implementation and its regression evidence establish the M0 disposition. [Architecture review](../architecture/review.md#planning-dispositions), [PR #3](https://github.com/Adithya-1508/MoleculeFlow/pull/3)

## Verification record

`git fetch origin main` and `git rev-parse origin/main` exited 0 on the
Windows workspace. `gh pr view 3`, `gh run list` and `gh run view` confirmed
the merge, exact push SHA, completed success and job steps. The job log and
artifact listing confirmed the test count and both uploads. The accepted
checkout's lockfile and SQL hashes matched the final WSL2 transcript. The
final retained WSL2 run of `bash scripts/verify_postgres.sh -m m0` exited 0
with 66 passed in 74.52 s. [Retained commands and results](t003-bootstrap-integrity-output.txt)

The documentation working tree passed `git diff --check` and the canonical
`scripts/validate_contracts.py` using the existing Windows CPython 3.12.13
environment. Both commands exited 0.
