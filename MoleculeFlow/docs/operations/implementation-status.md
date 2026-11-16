# Implementation status

Updated 2026-11-16. Active milestone is M0 Foundation. Phase 0.1 covered
A01, planning reconciliation, and the local engineering harness.
T001 is complete after TEST-M0-01 passed on Ubuntu 24.04.5 under WSL2.
T002 is complete and [PR #1](https://github.com/Adithya-1508/MoleculeFlow/pull/1)
is merged. [PR #2](https://github.com/Adithya-1508/MoleculeFlow/pull/2)
merged the CI trigger correction. Post-merge CI passed on main at
`8027227`. [Main workflow run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43732586798)

- **Ratified.** C1–C8 with C2 clarified, D01–D02, Apache-2.0, the pinned
  Spec Kit workflow, approved Python 3.12 toolchain and CPU-only resource
  budget. See the [A01 record](../architecture/decisions.md#a01-record).
- **Contracts.** Renewals commit expiry and LEASE_RENEWED together.
  T003 owns metadata-only migration 000 and exact version/checksum readiness.
  Migration 001 and lifecycle storage start in M1.
- **Evidence.** [Phase 0.1 verification](phase-0.1-verification.md) records the
  planning checks, Spec Kit analysis, environment probes and changed files.
  [T001 verification](t001-verification.md) records the Ubuntu WSL2 acceptance
  and supplemental Windows checks.
- **Local environment.** Ubuntu 24.04 under WSL2 is available with the
  configured 3 GiB cap. T003 uses the Docker Desktop Linux engine and a
  named PostgreSQL volume. Context Mode automatic hooks were unavailable
  on the installed Node version.
- **T002.** The [T002 verification report](t002-verification.md) records
  contract validation, the intentional failure, T001 regressions and CI results.
- **T003.** The [T003 verification report](t003-verification.md) records the
  PostgreSQL image, migration checks, readiness, local resource evidence
  and the passing implementation CI run. TEST-M0-03 passed on Ubuntu WSL2.
  [PR #3](https://github.com/Adithya-1508/MoleculeFlow/pull/3) awaits owner review.
