# MoleculeFlow

MoleculeFlow is a project to build infrastructure for running scientific AI
inference jobs. The design uses a Python control plane, PostgreSQL for durable
job state, and CPU and GPU workers with traceable inputs and results. The first
planned execution path uses a deterministic CPU mock. Later work will evaluate
deadline-aware scheduling with measured runtime and memory profiles.

**Current status.** M0 task T001 is complete. The repository contains the
specifications, contracts, and a verified CPU-only Python development
foundation. The job API, worker execution, and performance experiments are
planned. See the [implementation status](MoleculeFlow/docs/operations/implementation-status.md)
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
uv run --no-sync pytest -m m0
```

See the [full bootstrap instructions](MoleculeFlow/docs/operations/development.md#t001-cpu-only-bootstrap)
for interpreter setup, formatting checks, and supplemental Windows commands.
The [project README](MoleculeFlow/README.md) links the architecture, contracts,
and Spec Kit workflow.

MoleculeFlow is licensed under [Apache-2.0](LICENSE). Vendored GitHub Spec Kit
materials retain their [MIT license and attribution](MoleculeFlow/docs/architecture/upstream/LICENSE).
