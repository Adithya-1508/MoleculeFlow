# Feature Specification: Scientific model integration

**Feature Branch**: `007-scientific-inference`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M6.

## User Scenarios & Testing

### User Story 1 — Inspect reproducibility (Priority: P1)

As a scientist I can inspect the exact inputs, code, settings and environment of a result.

**Why this priority**: Inspect reproducibility is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M6-01.

**Acceptance scenario**: Given two pinned mock runs, when I read result manifests, then output bytes match and run-specific provenance identifies each execution.
### User Story 2 — Integrate a pinned Boltz adapter (Priority: P2)

As a scientist I can run a bounded structure fixture on a certified GPU and validate its outputs.

**Why this priority**: Integrate a pinned Boltz adapter is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M6-02.

**Acceptance scenario**: Given approved hardware and a pinned model/checkpoint, when a public fixture runs, then parsed structure identifiers, finite coordinates and expected confidence fields pass validation.
### User Story 3 — Certify resource and repeatability envelopes (Priority: P3)

As an operator I can decide which shapes fit the actual GPU.

**Why this priority**: Certify resource and repeatability envelopes is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M6-03.

**Acceptance scenario**: Given a target device and bounded fixtures, when cold and warm repeats run, then runtime and peak VRAM measurements support explicit acceptance limits.

### Edge Cases

- A changed weight, config or input digest changes execution identity.
- No arbitrary paths or pickle from user. Do not send sequences to remote MSA. Keep affinity opt-in and separately validated.
- Unsupported or OOM profile remains disabled. A CPU-only machine runs contract and fixture tests and marks GPU evidence pending.

## Requirements

**Scope**: Integrate a reproducible scientific adapter with a CPU mock baseline and evidence-based GPU certification.  
**Dependencies**: M3, M4.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M6-01**: A scientist MUST be able to inspect the exact inputs, code, settings and environment of a result.
- **FR-M6-02**: A scientist MUST be able to run a bounded structure fixture on a certified GPU and validate its outputs.
- **FR-M6-03**: As an operator I can decide which shapes fit the actual GPU.

### Non-functional Requirements

- **NFR-M6-01**: A changed weight, config or input digest changes execution identity.
- **NFR-M6-02**: No arbitrary paths or pickle from user. Do not send sequences to remote MSA. Keep affinity opt-in and separately validated.
- **NFR-M6-03**: Unsupported or OOM profile remains disabled. A CPU-only machine runs contract and fixture tests and marks GPU evidence pending.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
