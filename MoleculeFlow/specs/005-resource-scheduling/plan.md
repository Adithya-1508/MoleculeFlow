# Implementation Plan: Resource-aware scheduling

**Branch**: `005-resource-scheduling` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Match ready jobs to approved worker resources, then compare FIFO and deadline policies without weakening fairness or correctness.

## Technical Context

Use hard resource filters and tenant caps before scoring. Scan at most 64 eligible candidates with a rotating cursor. Rotate eligible tenants and use configured priority tiers inside each tenant, with an age override after 300 seconds. Within eligible tier choose minimum nonnegative slack when a profile exists, else FIFO fallback. Tie by enqueue time and job ID.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
