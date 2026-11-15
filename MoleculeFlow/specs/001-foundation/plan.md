# Implementation Plan: Repository foundation

**Branch**: `001-foundation` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Reproduce a low-memory development environment and validate planning contracts before coding.

## Technical Context

Python 3.12 with uv, Ruff, mypy, pytest and contract validators. PostgreSQL in a named Compose volume with a bounded pool. CI jobs for static, schema and PostgreSQL smoke checks. Record elapsed time and peak combined service memory on Windows/WSL2. Evaluate the CPU-only profile against the [approved host and service budgets](../../docs/operations/development.md). Use optional profiles for GPUs and observability.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.

## Development stack decision

Use PostgreSQL 17 for the baseline, with the exact supported minor image pinned by digest at M0. Use psycopg 3 and a bounded async connection pool in the API. Keep transaction SQL explicit for claims and guarded transitions. Use numbered transactional SQL migrations with a version-and-checksum ledger and a migration lock. M0 ships only metadata migration 000. Follow the [migration and readiness contract](data-model.md#migration-and-readiness). Migration 001 and lifecycle persistence are M1 work. The reaper uses a reserved pool. Use FastAPI and Pydantic for validation and a locked uv environment. Pin the CPU worker image separately from any scientific runtime image so framework dependencies do not force Torch or CUDA into minimal development.

Choose one migration runner that applies tracked SQL files. Record the runner, lock timeout and recovery commands at T003. Existing pinned schemas and OpenAPI remain the wire authority. Verify the implemented route definitions against them in CI.
