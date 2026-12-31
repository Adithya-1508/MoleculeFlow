# MoleculeFlow

MoleculeFlow is a project to build infrastructure for running scientific AI
inference jobs. The design uses a Python control plane, PostgreSQL for durable
job state, and CPU and GPU workers with traceable inputs and results. The first
planned execution path uses a deterministic CPU mock. Later work will evaluate
deadline-aware scheduling with measured runtime and memory profiles.

**Current status.** M1 durable job lifecycle is merged (T101–T103, PRs
#7–#9) and the v0.2.0 candidate is pending owner approval. M0 delivered the
locked CPU-only environment, contract checks and PostgreSQL foundation; M1
adds authenticated model discovery, verified tenant input storage, durable
idempotent submissions, job inspection, paginated listing and queued
cancellation. See the [implementation status](MoleculeFlow/docs/operations/implementation-status.md)
and [milestone roadmap](MoleculeFlow/ROADMAP.md).

## Development setup

Use Linux or WSL2 with **CPython 3.12.13** and **uv 0.11.17**. T001 acceptance
ran on Ubuntu 24.04 under WSL2. From the workspace root, run the locked install
and checks with the pinned interpreter available as `python3.12`.

```sh
cd MoleculeFlow
uv sync --locked --all-groups --no-python-downloads --python "$(command -v python3.12)"
uv run --no-sync ruff check .
uv run --no-sync mypy
bash scripts/verify_postgres.sh
```

See the [full bootstrap instructions](MoleculeFlow/docs/operations/development.md#t001-cpu-only-bootstrap)
for interpreter setup, formatting checks, and supplemental Windows commands.
The [T003 instructions](MoleculeFlow/docs/operations/development.md#t003-postgresql-foundation)
cover Docker, migration, readiness and evidence.
The [project README](MoleculeFlow/README.md) links the architecture, contracts,
and Spec Kit workflow.

MoleculeFlow is licensed under [Apache-2.0](LICENSE). Vendored GitHub Spec Kit
materials retain their [MIT license and attribution](MoleculeFlow/docs/architecture/upstream/LICENSE).
