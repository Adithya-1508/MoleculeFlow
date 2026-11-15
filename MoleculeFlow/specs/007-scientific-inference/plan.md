# Implementation Plan: Scientific model integration

**Branch**: `007-scientific-inference` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Integrate a reproducible scientific adapter with a CPU mock baseline and evidence-based GPU certification.

## Technical Context

Implement versioned adapter lifecycle, pinned model and weights, immutable provenance, local validated input/MSA artifacts and independent science checks. Use Boltz-2 as the first optional real adapter, structure prediction only by default. External MSA is disabled. Begin with one item and a bounded public fixture.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
