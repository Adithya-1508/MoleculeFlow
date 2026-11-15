# Implementation Plan: Dynamic batching and inference optimization

**Branch**: `006-dynamic-batching` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Group compatible mock jobs into bounded cohorts while preserving independent job identity, cancellation and result publication.

## Technical Context

Keep batch size one as baseline. Enable mock/certified models only. Batch key covers tenant, adapter/runtime/model digests, normalized execution config, shape and device class. Cap size at eight and gather wait at 25 ms. Admit each candidate only under memory and deadline profile estimates. Release every DB lock while waiting.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
