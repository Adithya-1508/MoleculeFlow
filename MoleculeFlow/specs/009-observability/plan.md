# Implementation Plan: Observability and operational tooling

**Branch**: `009-observability` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Trace a job from durable admission through worker attempts and diagnose failures without exposing sensitive inputs.

## Technical Context

Preserve structured logs and DB events from earlier milestones. Instrument API, claim, renew, worker, artifact and reaper spans with OpenTelemetry. Use links across asynchronous stages and bounded metric dimensions. Prometheus and Grafana run in an optional profile. Operational alerts use queue age, expiry and publish failures.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
