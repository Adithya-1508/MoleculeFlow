# Implementation Plan: Kubernetes deployment and scaling

**Branch**: `008-kubernetes` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Deploy and scale supervised workers on Kubernetes while preserving drain, recovery and shared artifact correctness.

## Technical Context

Package API, worker and reaper as separate Deployments from one pinned package. Use a migration Job, runtime secrets, readiness/liveness, resource limits, private service networking and PVC single-API mode. Multi-API mode requires verified shared storage. GPU workers request one device from approved device plugin.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
