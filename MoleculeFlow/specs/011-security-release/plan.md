# Implementation Plan: Security hardening and release readiness

**Branch**: `011-security-release` | **Date**: 2026-11-12 | **Spec**: [spec.md](spec.md)

## Summary

Deliver a candidate with scoped access, hardened dependencies, an exercised restore and explicit deployment limits.

## Technical Context

Run threat-model abuse tests, credentials rotation and least-privilege deployment checks. Generate SBOM and image provenance. Sign candidate artifacts if owner approves a signing identity. Review model/checkpoint, fixture and code licensing. Default deployment remains private.

**Target**: Linux containers on Windows/WSL2 or CI.  
**Tests**: pytest, schema validation and real PostgreSQL where state is involved.  
**Scale**: Bounded single-host profile first. Throughput targets require M9 measurement.

## Constitution Check

C1–C3 require commit and race evidence where applicable. C4 requires contract and traceability checks. C5 requires bounded and scoped resources. C6–C8 require reproducible evidence and CPU-only validation. Recheck against the finalized [data model](data-model.md) and [contracts](contracts/README.md) before implementation.

## Project Structure

Feature design: [research](research.md), [entities](data-model.md), [contracts](contracts/README.md), [validation](quickstart.md), [tasks](tasks.md). Planned source paths are recorded per task.

## Complexity Tracking

No constitution exceptions proposed.
