# MoleculeFlow Constitution

## Core Principles

1. **C1 Durable acknowledgment.** A job acknowledgment follows a committed database transaction with verified input references. Test ambiguous responses and database restarts. Declare the storage and failover assumptions behind durability.
2. **C2 Explicit transitions.** Every authoritative lifecycle mutation follows the transition table and commits with its durable audit event in the same PostgreSQL transaction. This includes successful lease renewal in RUNNING. After locking, lease-sensitive mutations validate current ownership, fencing and lease validity against database time. Rejected renewals append no successful renewal event. Race tests must use real PostgreSQL.
3. **C3 One publication.** Workers can execute repeatedly. Only a verified immutable manifest linked by the winning transaction is visible. Test retries, stale owners, and interrupted uploads.
4. **C4 Contracts before implementation.** Review OpenAPI, standalone schemas, error codes and migration compatibility before adding endpoints. Link requirements to acceptance evidence. Breaking changes require versioning and approval.
5. **C5 Resource and data boundaries.** Resolve tenant and worker identity server-side. Bound upload, queue, process, and device resources. GPU capacity is reused only after supervisor confirmation. Run cross-tenant and malformed-input tests.
6. **C6 Reproducibility with scope.** Persist resolved inputs, weights, adapter, runtime, seed and settings. State the reproducibility level for each adapter. Treat scientific validity as a separate evaluation.
7. **C7 Operability and evidence.** Correlate lifecycle logs, events and traces. Metrics use bounded labels. Benchmark claims require raw runs, hardware, configuration, baselines and variance.
8. **C8 Minimum operating complexity.** Keep one durable scheduling authority and one Python codebase until measured limits justify expansion. Minimal local validation must work on the declared 8 GB host.

## Engineering gates

Before implementation, validate contracts and review the feature spec, dependency scope and constitution check. Before accepting a milestone, execute its independent user journeys, failure tests and applicable migration/security checks. Record command, commit, environment and results. A failed correctness gate blocks milestone completion. Performance experiments that miss thresholds retain the baseline and record findings.

## Governance

The owner ratified C1–C8 with the C2 lease-renewal clarification under [A01](../../docs/architecture/decisions.md#owner-decisions). Changes to consistency, trust boundaries, external contracts or infrastructure topology require an approved ADR with alternatives, migration and rollback. Amendments increment the constitution version, identify affected features and update verification criteria. A feature plan may not waive an invariant.

Version 0.3.0 | Ratified 2026-11-15.
