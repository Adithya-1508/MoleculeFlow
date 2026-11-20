# MoleculeFlow

M1 durable job lifecycle · v0.2.0 candidate pending owner approval.

M0 provides the locked CPU-only environment, contract checks and PostgreSQL foundation. M1 adds authenticated model discovery, verified tenant input storage, durable idempotent submissions, job inspection, paginated listing and queued cancellation. M2–M10 cover worker execution, recovery, scheduling, batching, scientific inference, Kubernetes, observability, benchmarks and production release hardening.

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
- [M1 acceptance assessment](docs/operations/m1-acceptance.md)
- [v0.2.0 draft release notes](docs/operations/v0.2.0-release-notes.md)
- [M0 acceptance assessment](docs/operations/m0-acceptance.md)
- [v0.1.0 release notes](docs/operations/v0.1.0-release-notes.md)
- [Reproducible CPU-only bootstrap](docs/operations/development.md#t001-cpu-only-bootstrap)

## Spec Kit workflow

The feature documents follow the upstream specification, plan and task templates and use the upstream plan outputs for research, entities, contracts and validation. Numbered feature directories are proposed feature identifiers. The constitution is the project authority. ADRs, shared API contracts, traceability, benchmark and operations documents are MoleculeFlow extensions.

The [source manifest](docs/architecture/spec-kit-source-manifest.json) pins upstream templates and workflow references. Run the generated Codex workflows from this directory. The integration uses the pinned Python helpers. On Windows use the verified Python 3.12 launcher to run a helper if the python3 alias is unavailable. The selected feature is recorded in [.specify/feature.json](.specify/feature.json). The [implementation status](docs/operations/implementation-status.md) links the Phase 0.1 analysis and environment evidence.

MoleculeFlow uses the [Apache-2.0 license](../LICENSE). Vendored GitHub Spec Kit materials retain their [MIT license and attribution](docs/architecture/upstream/LICENSE).

Use the [M0 quickstart](specs/001-foundation/quickstart.md) to reproduce the foundation checks. Use the [M1 quickstart](specs/002-job-lifecycle/quickstart.md) to verify the durable lifecycle.

The source design starts with a single CPU queue and a filesystem artifact backend. Use [environment profiles](docs/operations/development.md) to choose local, GPU, Kubernetes or production-reference validation. The [fault matrix](docs/reliability/fault-matrix.md) defines the expected observations that distinguish successful recovery from duplicate publication.
