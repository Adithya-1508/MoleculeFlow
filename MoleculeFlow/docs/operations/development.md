# Environment and operations profiles

| Profile | Intended use | Budget estimates and components |
|---|---|---|
| A Windows 11 minimal | M0–M5 CPU work and unit/integration checks | Initial WSL2 memory cap of 3 GiB to leave host headroom. Compose API, PostgreSQL, one CPU supervisor, optional reaper. Target service RAM under 2 GiB combined, with 10 GiB free disk initially. These budgets are measured in M0. |
| B Optional GPU | M6 one approved device and bounded fixtures | First record GPU model, VRAM, driver, WSL2 device access, free disk and runtime. Use a separate image and preloaded model cache. Increase WSL memory only if host headroom allows. No universal VRAM floor is asserted. |
| C Kubernetes validation | M7 CPU cluster and separate GPU smoke | Use CI or another host with roughly 16 GiB RAM and 4+ logical CPUs for the full CPU cluster exercise. Start with one node and a single PVC-bound API. GPU validation requires a node with working device plugin and certified profile. |
| D Production reference | M10 operational design | Size from M9 and the intended concurrency. TLS ingress, independent database and artifact durability, dedicated workers, private metrics, restore procedures. |

Run heavy tools one at a time on the 8 GB host. Keep source and named volumes in the Linux filesystem when using WSL2. Disable Prometheus, Grafana, Collector, Kubernetes, GPU runtime and real model downloads in the minimal profile. If local headroom is inadequate, run PostgreSQL and one mock supervisor alone and run fault matrices on Linux CI.

## T001 CPU-only bootstrap

Use CPython **3.12.13** and uv **0.11.17**. Run from `MoleculeFlow/` in a
clean source tree with `uv.lock` present. For acceptance, use Linux or a WSL2
development distribution. Install the pinned [uv release](https://github.com/astral-sh/uv/releases/tag/0.11.17)
and make an existing CPython 3.12.13 interpreter available on `PATH` as
`python3.12`. If needed, provision the interpreter with `uv python install 3.12.13`
and use the path reported by `uv python find 3.12.13` in the sync command.

```sh
uv --version
python3.12 --version
uv sync --locked --all-groups --no-python-downloads --python "$(command -v python3.12)"
```

On Windows PowerShell, set `$python312` to the absolute path of the installed
CPython 3.12.13 executable. Verify the path with `& $python312 --version`, then
run `uv sync --locked --all-groups --no-python-downloads --python $python312`.
Preserve a failed exit status and stop before running checks. The locked sync
rejects a missing or stale `uv.lock` and rejects an explicitly selected
interpreter outside the supported version.

After a successful sync, run these checks in either shell.

```text
uv run --no-sync ruff check .
uv run --no-sync ruff format --check moleculeflow scripts tests
uv run --no-sync mypy
uv run --no-sync pytest -m m0
uv pip list --format freeze
```

For TEST-M0-01, repeat the bootstrap and checks in two independent clean source
trees with fresh virtual environments on the same platform. Compare the sorted
installed version lists, record the SHA-256 of `uv.lock`, and capture host
memory and free disk before setup. Platform-specific dependencies can differ
between Windows and Linux. In disposable copies, repeat the sync with `uv.lock`
absent and with an explicit, installed unsupported interpreter. Both must fail.

Pydantic 2.14.3 validates local settings. Ruff 0.15.12, mypy 2.0.0, and pytest
9.0.3 are locked development tools. The CPU-only profile has these environment
overrides, read when the application loads settings.

| Variable | Default | Allowed values |
|---|---|---|
| `MOLECULEFLOW_PROFILE` | `cpu` | `cpu` |
| `MOLECULEFLOW_MAX_PROCESSES` | `1` | Integer 1–4 |
| `MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS` | `30` | Integer 1–300 |

These bounds validate configuration inputs. The foundation runs lint, type
checks and unit tests without starting services. Service-memory measurements
belong to the later Compose verification.

## T002 planning checks

From `MoleculeFlow/`, run these commands after the locked bootstrap.

```sh
uv run --no-sync python scripts/validate_contracts.py
uv run --no-sync pytest -ra --junitxml=.tmp/check-results.xml
```

The validator checks OpenAPI 3.1, Draft 2020-12 schemas, contract examples
with format checking, lifecycle and event consistency, local links,
traceability, and pinned Spec Kit hashes. Resolution uses repository files
and registered schemas. A violation exits 1 and reports the artifact, rule,
and location on stderr. The optional positional argument points to a
disposable copy of the nested project with its workspace files alongside it.

GitHub Actions runs the same Ruff, mypy and pytest gates on Ubuntu 24.04 and
retains the JUnit report. Pytest runs the canonical validator, injects
failures into temporary copies, and runs the T001 settings regressions.

## Operator response

Queue age increases: check eligible pool capacity, blocked devices, reaper age and database wait. Rate-limit admission before adding workers if the DB is saturated. Orphan volume grows: inspect upload failures and tombstone/delete backlog. Lease expires: inspect runtime and heartbeat path, confirm supervisor exit and leave the physical slot quarantined until verified. Restore: stop admission and workers, restore DB and exact referenced artifact versions, verify checksums and result/attempt consistency, fence pre-restore worker sessions, then reopen traffic. Test readiness before resuming jobs.
