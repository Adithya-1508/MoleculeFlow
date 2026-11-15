# Implementation Plan: Fault tolerance and recovery

**Branch**: `004-recovery` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Recover expired work, bound retries, and handle partial failures without invalid publication.

## Technical Context

Run independent reaper using same DB transition module. Guard expiry by database time after locking. Bound recovery sweeps and jittered backoff. Use candidate tombstones and durable delete retries. Validate safety with deterministic and real DB interleavings.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
