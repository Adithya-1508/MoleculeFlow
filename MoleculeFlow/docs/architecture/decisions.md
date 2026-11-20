# Technical decision register

D01 and D02 were accepted under A01 on 2026-11-15. The initial Linux-local
storage portion of D03 is accepted in [ADR 0003](../adr/0003-input-artifacts.md).
The multi-replica portion of D03 and D04–D09 remain proposed.

The owner approved [ADR 0002](../adr/0002-submission-manifest.md) for T101 on
2026-11-18. It defines the immutable submission manifest and its public digest.

The owner approved [ADR 0004](../adr/0004-job-query-cancellation.md) for T103
on 2026-11-20. It defines job cursors, queued cancellation audit and retention,
and enabled model discovery.

| ADR | Recommended decision | Alternatives and consequence | Evidence or revisit criterion |
|---|---|---|---|
| D01 | PostgreSQL queue with short pull transactions | Redis Streams adds independent state, pending-entry recovery and reconciliation. A split queue needs an outbox or equivalent durable transfer plus consumer dedupe. Temporal adds workflow orchestration capacity and operational scope. | Profile indexed claims under open-loop load before adding a queue. See [protocol](../reliability/protocol.md). |
| D02 | Python control plane and scheduler module, independent reaper process | Go may help CPU-bound scheduling but changes build and deployment and does not remove DB contention. Push introduces worker availability and assignment recovery coordination. | Profile claim CPU versus DB latency and compare a bounded prototype only if CPU dominates. |
| D03 | Immutable local artifact volume initially, S3-compatible interface for multi-replica | Database blobs create backup and storage pressure. The community MinIO repository is archived. Evaluate maintained provider compatibility and license before selecting one. | Test write-once, checksums, version reads, conditional deletion and restore. [MinIO source](https://github.com/minio/minio) |
| D04 | Kubernetes Deployments for supervised worker pools | Kubernetes Jobs can suit cold, long isolated work but add pod startup and another per-job lifecycle. KServe is an integration candidate for preexisting serving endpoints. | Compare warm throughput, startup time and drain behavior. [Jobs](https://kubernetes.io/docs/concepts/workloads/controllers/job/) |
| D05 | Profile-guided least slack experiment, FIFO fallback | EDF lacks job-size signal. Global optimization introduces cross-worker coordination. Deadline policy cannot promise completion times. | Paired experiments and calibration gates in [research](differentiation.md). |
| D06 | Exclusive GPU process with bounded inputs and supervised exit | Fractional GPU sharing, MIG and memory reclamation add hardware dependencies. Report fragmentation and OOM separately. | Device profiles must demonstrate fit on target hardware. |
| D07 | Fixed model catalog and adapter interface | Ray Serve, BentoML, Triton and vLLM can inform adapters. Their serving and batching features do not replace the job protocol. | Certify independent output mapping before enabling batch size above one. See [research](differentiation.md). |
| D08 | Structured logs and DB events first, OTel and Prometheus at M8, Grafana optional | Mandatory observability stack adds local memory and setup cost. | Verify correlation, cardinality and failure visibility on enabled profile. |
| D09 | Authenticated trusted organization with logical tenant isolation | Hostile tenant isolation would need stronger worker separation, supply-chain controls and independent security testing. | Release gate verifies tenant access and workload boundary. |

## Owner decisions

| Gate | Before | Resolution |
|---|---|---|
| A01 | M0 implementation | Approved 2026-11-15. Ratified C1–C8 with the C2 clarification, D01–D02, the local resource budget and Apache-2.0. |
| A02 | GPU certification in M6 | Select GPU and VRAM, pin model and weights with licenses, approve public fixture set and profiling budget. CPU mock continues independently. |
| A03 | Multi-replica artifact profile in M7 | Select maintained S3-compatible provider or approved shared storage, verify semantics and choose backup/RPO. Single-replica PVC test can proceed. |
| A04 | M10 external exposure | Approve auth provider, retention, permitted data, credential rotation and public access boundary. |
| A05 | Enable experimental scheduler or batching by default | Approve workload representativeness and quantitative gates after M9 evidence. |

## A01 record

- **Durability and topology.** PostgreSQL is the durable pull queue and transaction authority. Keep the Python control plane and scheduler with an independently runnable reaper. This keeps recovery within one scheduling authority and avoids operating a second queue. See [D01 ADR](../adr/0001-postgresql-pull.md) and the [transition protocol](../reliability/protocol.md).
- **C2 clarification.** Committed RUNNING lease renewals append a durable event atomically with the expiry update. This preserves audit history across process and telemetry failures. See the [constitution](../../.specify/memory/constitution.md), [event contract](../../contracts/events.md) and [recovery tests](../../specs/004-recovery/quickstart.md).
- **Foundation boundary.** Approve metadata-only migration 000 for migration-aware readiness. The [M0 data model](../../specs/001-foundation/data-model.md) defines the gate. Migration 001 and job persistence belong to M1.
- **Development and release.** Approve the CPU-only profile, initial 3 GiB WSL2 cap, combined service target below 2 GiB and at least 10 GiB free disk. Feasibility requires measured [M0 evidence](../../specs/001-foundation/quickstart.md). Approve Python 3.12, uv, Ruff, pytest, mypy, local Git initialization, and the [pinned Spec Kit revision](spec-kit-source-manifest.json). The project uses [Apache-2.0](../../../LICENSE) with [upstream MIT terms and attribution](upstream/LICENSE) preserved.

Routine defaults such as port numbers, logging format, test fixtures and lock timeouts can be implemented inside the approved feature scope. Keep the proposed baseline and experiment opt-ins visible in configuration review. The owner gates above identify decisions that affect behavior, cost, security or scientific claims.
