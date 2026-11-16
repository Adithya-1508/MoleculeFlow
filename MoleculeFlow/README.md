# MoleculeFlow

M0 foundation · v0.1.0 foundation release candidate.

M0 provides a locked CPU-only development environment, contract validation in CI, and a PostgreSQL foundation with transactional bootstrap and health endpoints. M1 plans durable job submission, reads and cancellation. Worker leases, mock execution, scientific inference and GPU scheduling belong to later milestones.

- [Executive architecture and diagram](docs/architecture/system-plan.md)
- [Engineering constitution](.specify/memory/constitution.md)
- [Roadmap and dependency map](ROADMAP.md)
- [Technical decisions and owner gates](docs/architecture/decisions.md)
- [Lifecycle and consistency protocol](docs/reliability/protocol.md)
- [API contract](contracts/openapi.yaml)
- [Traceability](TRACEABILITY.md)
- [Risk register](docs/architecture/risks.md)
- [Independent review](docs/architecture/review.md)
- [Benchmark design](docs/performance/verification.md)
- [Current implementation status](docs/operations/implementation-status.md)
- [M0 acceptance assessment](docs/operations/m0-acceptance.md)
- [v0.1.0 release notes](docs/operations/v0.1.0-release-notes.md)
- [Reproducible CPU-only bootstrap](docs/operations/development.md#t001-cpu-only-bootstrap)

## Spec Kit workflow

The feature documents follow the upstream specification, plan and task templates and use the upstream plan outputs for research, entities, contracts and validation. Numbered feature directories are proposed feature identifiers. The constitution is the project authority. ADRs, shared API contracts, traceability, benchmark and operations documents are MoleculeFlow extensions.

The [source manifest](docs/architecture/spec-kit-source-manifest.json) pins upstream templates and workflow references. Run the generated Codex workflows from this directory. The integration uses the pinned Python helpers. On Windows use the verified Python 3.12 launcher to run a helper if the python3 alias is unavailable. The selected feature is recorded in [.specify/feature.json](.specify/feature.json). The [implementation status](docs/operations/implementation-status.md) links the Phase 0.1 analysis and environment evidence.

MoleculeFlow uses the [Apache-2.0 license](../LICENSE). Vendored GitHub Spec Kit materials retain their [MIT license and attribution](docs/architecture/upstream/LICENSE).

Use the [M0 quickstart](specs/001-foundation/quickstart.md) to reproduce the foundation checks. The [M1 specification](specs/002-job-lifecycle/spec.md) describes the next planned milestone.

The source design starts with a single CPU queue and a filesystem artifact backend. Use [environment profiles](docs/operations/development.md) to choose local, GPU, Kubernetes or production-reference validation. The [fault matrix](docs/reliability/fault-matrix.md) defines the expected observations that distinguish successful recovery from duplicate publication.
