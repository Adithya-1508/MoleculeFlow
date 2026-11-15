# Implementation status

Updated 2026-11-15. Active milestone is M0 Foundation. Phase 0.1 covered
A01, planning reconciliation, and the local engineering harness.
T001 is complete after TEST-M0-01 passed on Ubuntu 24.04.5 under WSL2.
T002 implementation, local verification and GitHub Actions verification
are complete. TEST-M0-02 passed. Owner approval is pending on
[PR #1](https://github.com/Adithya-1508/MoleculeFlow/pull/1). T003 remains open.

- **Ratified.** C1–C8 with C2 clarified, D01–D02, Apache-2.0, the pinned
  Spec Kit workflow, approved Python 3.12 toolchain and CPU-only resource
  budget. See the [A01 record](../architecture/decisions.md#a01-record).
- **Contracts.** Renewals commit expiry and LEASE_RENEWED together.
  T003 owns metadata-only migration 000 and exact version/checksum readiness.
  Migration 001 and lifecycle storage start in M1.
- **Evidence.** [Phase 0.1 verification](phase-0.1-verification.md) records the
  planning checks, Spec Kit analysis, environment probes and changed files.
  [T001 verification](t001-verification.md) records the Ubuntu WSL2 acceptance
  and supplemental Windows checks. Runtime PostgreSQL and service-memory
  evidence is pending.
- **Local environment.** Ubuntu 24.04 under WSL2 is available with the
  configured 3 GiB cap. The Docker Linux engine was unavailable in the
  previous probe and remains to be verified for T003. Context Mode automatic
  hooks were unavailable on the installed Node version.
- **T002.** The [T002 verification report](t002-verification.md) records
  contract validation, the intentional failure, T001 regressions and CI results.
