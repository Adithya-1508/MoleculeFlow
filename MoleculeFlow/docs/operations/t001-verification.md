# T001 verification

Run on 2026-11-15 against the working tree. `git rev-parse --verify HEAD`
exited 128 because the repository has no commits.
[TEST-M0-01](../../specs/001-foundation/quickstart.md#test-m0-01--bootstrap-a-clean-environment)
passed on Ubuntu 24.04.5 under WSL2. Windows results are supplemental evidence.
The published transcripts use placeholders for local paths and retain the
recorded commands, checksums, results, and measurements.

## Ubuntu WSL2 acceptance

The [Linux command transcript](t001-linux-output.txt) records setup, both
dependency inventories, elapsed times, checks, exit codes and resource readings.
The harness ran through `wsl -d Ubuntu-24.04 -- bash` and exited 0. It installed
uv 0.11.17 in `~/.local/bin` and CPython 3.12.13 with `uv python install 3.12.13`.
Linux RTK was unavailable, so the transcript retains direct command output.

Each snapshot was copied from the working tree to a separate directory on
native ext4 under the Linux home directory. Each kept `AGENTS.md` at the
workspace root and the Python project in `MoleculeFlow/`. The harness excluded
Git metadata and generated caches, compared eight bootstrap inputs against the
canonical files, and started each install with an absent `.venv` and uv cache.

| TEST-M0-01 check | Ubuntu WSL2 result |
|---|---|
| `uv sync --locked --all-groups --no-python-downloads --python <CPython 3.12.13>` | Exit 0 in A and B. Setup took 14 s and 16 s, respectively. |
| `uv pip list --format freeze` and sorted inventory comparison with `cmp` | Exit 0. Both inventories contain the same 16 installed versions. |
| `uv run --no-sync ruff check .` and `uv run --no-sync ruff format --check moleculeflow tests` | Exit 0 in both snapshots. |
| `uv run --no-sync mypy` | Exit 0 in both snapshots. Three source files checked per run. |
| `uv run --no-sync pytest -m m0` | Exit 0 and 11 passed in each snapshot, including eight invalid settings cases. |
| Locked sync in a separate snapshot with `uv.lock` removed | Exit 2 for the missing lockfile. No lockfile was generated. |
| Locked sync in a separate snapshot with `/usr/bin/python3` (CPython 3.12.3) | Exit 2 for an incompatible runtime. No virtual environment was created. |
| `sha256sum uv.lock` | Both copies and the canonical lock matched the SHA-256 below. The canonical hash was identical before and after the run. |

The x86-64 WSL2 kernel reported two logical CPUs, 2,979,580 KiB total usable
memory, 2,609,764 KiB available before setup and 2,592,232 KiB available afterward.
Swap totaled 2,097,152 KiB and remained unused at both readings. The 3 GiB WSL2
cap was confirmed from `memory=3GB` in the Windows `.wslconfig`. Initial free
disk was 169,354,964 KiB on the Windows backing drive and 1,000,678,488 KiB
reported by the native ext4 filesystem. The backing drive exceeded the 10 GiB
starting floor. Combined service memory is measured during T003.

## Windows setup and checks

The [command transcript](t001-windows-output.txt) records the repeated setup,
negative cases, dependency inventories, exit codes, and host readings. The
verification copied the project source into separate disposable directories,
excluding generated caches and environments. The snapshots each created their
own `.venv`. A preliminary PyPI install populated the uv artifact cache, and
each snapshot used a separate copy of that cache with networking disabled.
SHA-256 comparisons matched the seven bootstrap inputs across both snapshots
and the working tree, including the interpreter pin, project configuration,
lockfile, source, tests, and bootstrap instructions.

| TEST-M0-01 check | Windows result |
|---|---|
| Documented `uv sync --locked --all-groups --no-python-downloads --python <CPython 3.12.13>` | Both exit 0. Wall time 15.50 s in A and 14.45 s in B. The lockfile hash stayed the same. |
| `uv pip list --format freeze` | Both exit 0. The sorted installed inventories matched across all 17 distributions. |
| Ruff, Ruff format, mypy, `pytest -m m0` | All exit 0 in both snapshots. Pytest passed 11 cases per snapshot, including eight rejected settings values. |
| Locked sync with `uv.lock` omitted | Exit 2 for missing `uv.lock`. No lockfile was generated. |
| Locked sync with explicit CPython 3.11.6 | Exit 2 for an incompatible runtime. No virtual environment was created. |

The Windows and Linux transcripts differ by one installed version,
`colorama==0.4.6`. The approved lock installs this pytest dependency
only when `sys_platform == 'win32'`. Both inventories agree on the
other 16 distributions.

Windows 11 build 26300 on AMD64 reported 8,419,024,896 bytes of physical
RAM. Available RAM was 793,808,896 bytes before setup and 939,692,032 after
the checks. Free disk was 175,862,079,488 bytes before setup, above the
10 GiB floor, and 175,585,689,600 bytes afterward. The readings are host
snapshots from `GlobalMemoryStatusEx` and `shutil.disk_usage`.

CPython 3.12.13 and uv 0.11.17 enforce the runtime and sync baseline. Pydantic
2.14.3 validates settings. Ruff 0.15.12, mypy 2.0.0, and pytest 9.0.3 are
development-only. See the [bootstrap instructions](development.md#t001-cpu-only-bootstrap).

Lockfile SHA-256
`4F6A140F26A8624CFCEDB3A943C9FA10BD6C3128D52A7C51B0F2470C277F612B`.
The Git attributes set LF checkout endings for the lockfile.

## Working-tree checks and diagnostics

| Command or check | Observed result |
|---|---|
| `uv lock --python <CPython 3.12.13> --no-python-downloads` | Exit 0. Resolved 18 lock entries after network access was approved. The sandbox attempt exited 2 with a PyPI DNS error. |
| `uv sync --locked --all-groups --no-python-downloads --python <CPython 3.12.13>` | Exit 0 for the preliminary PyPI install. Installed 17 Windows distributions. The additional lock entry represents the virtual project. |
| `uv run --no-sync pytest -q --tb=short tests/unit/test_settings.py` | RED exit 1, 11 failures with the settings module absent. The default-settings test explicitly reported the missing module. |
| `uv run --no-sync pytest -q tests/unit/test_settings.py` | GREEN exit 0, 11 passed. |
| `uv lock --check --offline --no-python-downloads --python <CPython 3.12.13>` | Exit 0. The working-tree lock was current. |
| `rtk uv run --no-sync ruff check .` | Exit 0 after excluding only the pinned `.specify/scripts/python` upstream helpers. A direct pre-exclusion Ruff run reported 18 E501 violations in those helpers. |
| `rtk uv run --no-sync ruff format --check moleculeflow tests` | Exit 0, three files formatted. |
| `rtk uv run --no-sync mypy` | Exit 0, three source files checked. |
| `rtk uv run --no-sync pytest` | Exit 0 after refactoring, 11 passed in the full project suite. |

RTK 1.2.0 was invoked by absolute path. Direct commands retained the full
failure output when the RTK recall entry for the initial Ruff run was unavailable.
The Windows `python3.12.exe` found first on PATH was a stale Chocolatey shim.
The final checks used the verified uv-managed launcher by absolute path.
