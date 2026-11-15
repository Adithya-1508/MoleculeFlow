# ADR 0001 — PostgreSQL-backed pull dispatch

Status: accepted under A01 on 2026-11-15. Proposed 2026-11-12.

## Context

An acknowledged job must survive API process failure, and lease claims need to be atomic with attempts and audit state. The initial target is a single 8 GB development host. Work is one independently retryable inference job per request.

## Decision

The job row is the queue item. The worker polls the private API with bounded idle backoff. The API selects eligible rows, acquires locks in the documented order, commits an attempt and receipt, and returns its grant. A reaper advances retryable and expired work. PostgreSQL retains submission, execution, claim and result metadata. Durable events are in the same transaction as mutations. Delivery occurs through the claim grant contract.

## Alternatives

Redis Streams consumer groups offer pending delivery and reclaim, but acceptance plus delivery would span stores. An outbox plus idempotent publication and reconciliation would be necessary before relying on that path. Temporal handles durable workflow execution and activity retry, with operational and data-model cost. A managed task queue introduces cloud dependency. Kubernetes Jobs can express ephemeral per-job isolation but impose startup cost and a separate job state to reconcile. Worker pull with a warmed pool fits the baseline.

## Consequences

Polling adds load and can miss a locked earlier row. No strict global priority is promised. Control operations have reserved DB capacity. Measure queue table bloat, claim and renew p95, lock wait and sustained offered load. PostgreSQL queue throughput and durability depend on infrastructure. Stale workers can compute, and the DB rejects unauthorized publication.

## Revisit and migration

After M9, use recorded workload evidence to justify a topology change. If dispatch traffic dominates, first benchmark tuned indexes, poll backoff and smaller scans. If a broker is still justified, require a new ADR with an outbox, consumer dedupe by job/attempt, replay and repair procedures, a migration without two authoritative dispatchers and rollback to the PostgreSQL path. Review the [consistency protocol](../reliability/protocol.md).
