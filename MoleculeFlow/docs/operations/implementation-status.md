# Implementation status

Updated 2026-11-16. T001–T003 are complete and the M0 technical gates passed.
The [M0 acceptance assessment](m0-acceptance.md) records the decision basis
for owner sign-off on the v0.1.0 foundation candidate. The next planned
milestone is M1 durable lifecycle.

Updated 2026-11-18 for T101. The owner accepted durable submission and
migration 001. The changes merged in [PR #7](https://github.com/Adithya-1508/MoleculeFlow/pull/7)
at `f9405103fb05313718f2543a7b096e229d7bad74`. The
[post-merge deterministic suite](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44308378666)
passed on that commit with an accepted baseline of 89 tests.
The [T101 verification report](t101-verification.md) records results,
resource measurements and the advisory Gemini timeout.

The owner accepted T102. [PR #8](https://github.com/Adithya-1508/MoleculeFlow/pull/8)
merged at `2581cf5c7cbd1359d1be6ecba20dc64aaa0a00c2`.
[Post-merge deterministic CI](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/44345979809)
passed against the 144-test baseline. See the [T102 report](t102-verification.md).
T103 passed [local verification](t103-verification.md) with 162 tests.
Independent review and owner acceptance remain open.

- **Ratified.** C1–C8 with C2 clarified, D01–D02, Apache-2.0, the pinned
  Spec Kit workflow, approved Python 3.12 toolchain and CPU-only resource
  budget. See the [A01 record](../architecture/decisions.md#a01-record).
- **Contracts.** T003 ships metadata-only migration 000 and exact
  version/checksum readiness. Migration 001 and lifecycle storage start in M1.
  Atomic expiry and LEASE_RENEWED writes are part of the future renewal contract.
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
  PR #1 shipped the validator and PR #2 corrected the CI trigger.
- **T003.** The [T003 verification report](t003-verification.md) records the
  PostgreSQL image, migration checks, readiness, local resource evidence
  and the passing implementation CI run. TEST-M0-03 passed on Ubuntu WSL2.
  [PR #3](https://github.com/Adithya-1508/MoleculeFlow/pull/3) merged at
  `142f0738edf204f7a383d35ef979ec92427e642c` and the
  [post-merge checks](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43912960138)
  passed all 66 tests.
