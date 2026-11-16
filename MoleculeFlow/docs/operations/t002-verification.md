# T002 verification

Verified 2026-11-15 for FR-M0-02, NFR-M0-02 and
[TEST-M0-02](../../specs/001-foundation/quickstart.md#test-m0-02--validate-planning-contracts).
The working tree was based on the accepted T001 commit
`2e130098d22a9c821637a55e95796f391303ac64`. Implementation, local verification
and GitHub Actions verification are complete. TEST-M0-02 passed.

## Local results

The [Linux command transcript](t002-linux-output.txt) records command
output, exit codes, timing, dependency inventories, checksums and resource
readings. It was captured through `wsl -d Ubuntu-24.04 -- bash` on Ubuntu
24.04.5 under WSL2, x86-64, using CPython 3.12.13 and uv 0.11.17.

| Check | Observed result |
|---|---|
| `uv sync --locked --all-groups --no-python-downloads --python <CPython 3.12.13>` | Exit 0 in both fresh native ext4 snapshots with independent empty uv caches and virtual environments. |
| `uv lock --check --offline` and `uv pip list --format freeze` | Exit 0 in both snapshots. All 35 installed versions matched between the two sorted Linux inventories. |
| Ruff lint and format, mypy | All exit 0 in both snapshots. mypy checked four source files. |
| `uv run --no-sync pytest -ra --junitxml=.tmp/check-results.xml` | Exit 0, 25 passed in each fresh snapshot before the review follow-up. |
| Final review follow-up on a fresh native snapshot | Locked sync, lock check, Ruff lint and format, mypy and the standalone CLI all exited 0. Pytest exited 0 with 27 passed, including 16 planning cases and 11 T001 cases. |
| `uv run --no-sync python scripts/validate_contracts.py` | Exit 0 for both copies. Output matched using two Python hash seeds. |
| Intentional dangling OpenAPI reference in a disposable snapshot | CLI exit 1 with the file, rule, JSON Pointer and missing target. The canonical artifact still matched the valid snapshot byte for byte. |
| T001 rejected inputs | The 11 settings tests passed independently. A missing lockfile and explicit CPython 3.12.3 both returned exit 2. |

The valid Windows baseline supported test-first development. Before the
validator module existed, `.venv/Scripts/python.exe -m pytest -q --tb=short
tests/contract/test_planning.py` exited 1 with a collection error for the
missing `scripts` module.

A focused follow-up regression first reproduced an unhandled error when
`$defs` was malformed. Validating the metaschema before traversing the
registry produced the expected schema diagnostic and passed the test.

The configured WSL2 cap is 3 GiB with two logical processors and 2 GiB
swap. Linux reported 2,979,572 KiB total usable memory, 2,610,936 KiB
available before checks and 2,600,200 KiB afterward. Swap usage was zero
at both readings. Starting free disk was 171,992,288 KiB on the Windows
backing drive and 1,000,023,976 KiB on ext4. Both exceeded the 10 GiB
floor. These readings characterize the local validation environment.

## Dependencies

Locked SHA-256
`cd0c59b45671e336fce9509835d955c45a34fb9f033bbceab7396aea5e6a58fe`.
All additions are in the development group. PyPI release metadata for the
19 new versions reported permissive licenses and no listed active
advisories on the verification date. Both fresh Linux installs ran under
CPython 3.12.13.

| Direct dependency | Locked version and use |
|---|---|
| openapi-spec-validator | 0.9.0, OpenAPI 3.1 structural and operation validation. |
| jsonschema | 4.26.0, Draft 2020-12 schema and fixture validation. |
| jsonschema-path | 0.5.0, supplies the OpenAPI validator with offline file handlers. |
| referencing | 0.37.0, resolves JSON Pointers and schema resources from the repository registry. |
| PyYAML | 6.0.3, parses the OpenAPI YAML using a SafeLoader subclass that rejects duplicate and non-string keys. |
| rfc3339-validator | 0.1.4, enables the date-time format checker used by the examples. |
| markdown-it-py | 4.3.0, parses planning links and headings without treating fenced samples as links. |
| types-jsonschema, types-PyYAML | 4.26.0.20261006 and 6.0.12.20261113, supply typing for the existing strict mypy check. |

Transitive locked additions are attrs 26.1.0, jsonschema-specifications
2025.9.1, lazy-object-proxy 1.13.0, mdurl 0.1.2,
openapi-schema-validator 0.9.0, pathable 0.6.0, pydantic-settings
2.16.3, python-dotenv 1.2.4, rpds-py 2026.9.1 and six 1.17.0.

The [T001 inventories](t001-verification.md#windows-setup-and-checks)
differed only by `colorama==0.4.6`. The lock attaches this dependency to
pytest with the marker `sys_platform == 'win32'`, which accounts for the
17 Windows entries and 16 Linux entries.

## Harness and publication

Codex implemented and verified the change. The installed Antigravity CLI
listed `gemini-3.8-flash-medium` and `gemini-3.8-flash-low` using its
existing authentication. Consultation snapshots carried only relevant
files. Session deny rules blocked writes, commands, web and MCP tools,
and known credential locations. The first consultation reached the
authenticated backend and exceeded its 100-second limit without a full
report. Codex reviewed the authoritative files and Phase 0.1 evidence directly.

The second session completed in 36.3 seconds using
`gemini-3.8-flash-low`. It reported 47,530 input tokens, including
34,396 cache-read tokens, and 1,567 output tokens. Codex session token
totals were unavailable in the verification tools.

The review led to a canonical pytest case that launches the documented
CLI and an invalid inline OpenAPI example that exercises UUID checking
through a schema reference. The existing relative-file fixture
demonstrates the offline OpenAPI lookup. The schema bundle uses a
registered absolute identifier and retains Draft 2020-12 base URI
semantics. [JSON Schema Core](https://json-schema.org/draft/2020-12/json-schema-core#name-the-id-keyword)

## GitHub Actions

Subsequent disposition on 2026-11-16. The owner accepted T002 and PR #1
merged. PR #2 merged the CI trigger correction. Post-merge CI succeeded
at `8027227`. [Main workflow run](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43732586798)

[PR #1](https://github.com/Adithya-1508/MoleculeFlow/pull/1) targets `main`
from `feat/t002-contract-validation`. The **MoleculeFlow checks** workflow
passed on both the [branch push](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43721751036)
and the [pull request event](https://github.com/Adithya-1508/MoleculeFlow/actions/runs/43721776747)
for implementation commit `d2502eb0846ad38b8f7b48fcf96efc0aa4de9a63`.

Run 43721776747 checked out PR merge commit
`c07082562227672348dd715eff1dc0d5e32f9dfa` against the accepted T001 base.
Job `checks` (132835131909) succeeded. Locked installation, Ruff lint,
Ruff formatting, mypy, pytest and report upload each ran successfully.
Pytest reported 27 passed in 11.01 seconds. The run retains the
`check-results` JUnit artifact (14164912298).

The [PR checks](https://github.com/Adithya-1508/MoleculeFlow/pull/1/checks)
show the result for the head that contains this evidence update.
Owner merge approval is pending.
