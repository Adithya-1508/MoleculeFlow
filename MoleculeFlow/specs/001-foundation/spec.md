# Feature Specification: Repository foundation

**Feature Branch**: `001-foundation`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M0.

## User Scenarios & Testing

### User Story 1 — Bootstrap a clean environment (Priority: P1)

As a contributor I can install locked dependencies and run checks from a fresh Linux or WSL2 checkout.

**Why this priority**: Bootstrap a clean environment is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M0-01.

**Acceptance scenario**: Given a clean checkout, when the documented setup runs twice, then the second run uses identical dependency versions and checks pass.
### User Story 2 — Validate planning contracts (Priority: P2)

As a reviewer I can detect broken schemas and requirement mappings before implementation.

**Why this priority**: Validate planning contracts is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M0-02.

**Acceptance scenario**: Given an invalid reference or example, when the planning validation runs, then CI fails with the file and error.
### User Story 3 — Prove the local storage profile (Priority: P3)

As an operator I can restart dependencies and keep the local development state.

**Why this priority**: Prove the local storage profile is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M0-03.

**Acceptance scenario**: Given a PostgreSQL volume bootstrapped with migration 000, when Compose restarts PostgreSQL, then the migration record and test sentinel persist and readiness returns when every dependency is healthy.

### Edge Cases

- Reject missing lockfile, unsupported runtime and configuration with unbounded defaults.
- Resolve every local reference and validate examples with format checking.
- Readiness requires connectivity and the exact supported migration versions and SHA-256 checksums. Empty, mismatched, partially applied, in-progress and unsupported states fail the migration gate.

## Requirements

**Scope**: Reproduce a low-memory development environment and validate planning contracts before coding.  
**Dependencies**: A01.  
**Non-goals**: Migration 001, job tables and other work in later [roadmap](../../ROADMAP.md) milestones are out of scope.

### Functional Requirements

- **FR-M0-01**: A contributor MUST be able to install locked dependencies and run checks from a fresh Linux or WSL2 checkout.
- **FR-M0-02**: A reviewer MUST be able to detect broken schemas and requirement mappings before implementation.
- **FR-M0-03**: As an operator I can restart dependencies and keep the local development state.

### Non-functional Requirements

- **NFR-M0-01**: Reject missing lockfile, unsupported runtime and configuration with unbounded defaults.
- **NFR-M0-02**: Resolve every local reference and validate examples with format checking.
- **NFR-M0-03**: Readiness requires connectivity and the exact supported migration versions and SHA-256 checksums. Empty, mismatched, partially applied, in-progress and unsupported states fail the migration gate.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains. Record the 3 GiB WSL2 cap, at least 10 GiB starting free disk and a measured combined service peak below 2 GiB for the CPU-only profile.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
