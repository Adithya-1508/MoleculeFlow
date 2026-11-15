# Implementation Plan: Durable job lifecycle

**Branch**: `002-job-lifecycle` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Accept and query a durable job and cancel queued work under authenticated tenant identity.

## Technical Context

Use a short transaction for submission, tenant quota, idempotency key and initial event. Store verified input bytes before referencing them. Validate model/version and canonicalize normalized requests. Keep submit/status/cancel API worker-independent. Use the canonical OpenAPI.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
