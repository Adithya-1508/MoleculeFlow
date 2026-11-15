# Feature Specification: Security hardening and release readiness

**Feature Branch**: `011-security-release`  
**Created**: 2026-11-12  
**Status**: Draft  
**Input**: MoleculeFlow milestone M10.

## User Scenarios & Testing

### User Story 1 — Enforce tenant and worker boundaries (Priority: P1)

As a security reviewer I can verify that principals access only authorized resources and operations.

**Why this priority**: Enforce tenant and worker boundaries is the user journey for capability 1 in this milestone.

**Independent Test**: TEST-M10-01.

**Acceptance scenario**: Given a tenant token and guessed artifact, job or internal worker ID, when the client reads or mutates it, then access is denied and no data is exposed.
### User Story 2 — Restore and reject stale traffic (Priority: P2)

As an operator I can recover a coherent service after backup restore.

**Why this priority**: Restore and reject stale traffic is the user journey for capability 2 in this milestone.

**Independent Test**: TEST-M10-02.

**Acceptance scenario**: Given a restore with an old active grant, when the old worker tries to renew or publish, then its credential is rejected and verified artifacts remain readable.
### User Story 3 — Assemble release evidence (Priority: P3)

As a maintainer I can approve a candidate with a known dependency and license inventory.

**Why this priority**: Assemble release evidence is the user journey for capability 3 in this milestone.

**Independent Test**: TEST-M10-03.

**Acceptance scenario**: Given a pinned candidate, when CI produces artifacts, then operator documentation lists component digests, risks, tested profiles and unresolved owner decisions.

### Edge Cases

- Exercise token rotation, expired epochs, upload traversal, oversized inputs and malformed model payloads.
- Test corrupt/missing backup object, old fence values and partially restored storage.
- Block public release on unresolved critical/high release findings or unapproved data/storage/security boundaries.

## Requirements

**Scope**: Deliver a candidate with scoped access, hardened dependencies, an exercised restore and explicit deployment limits.  
**Dependencies**: M9 and prior gates.  
**Non-goals**: Later milestones in the [roadmap](../../ROADMAP.md) remain out of scope.

### Functional Requirements

- **FR-M10-01**: A security reviewer MUST be able to verify that principals access only authorized resources and operations.
- **FR-M10-02**: As an operator I can recover a coherent service after backup restore.
- **FR-M10-03**: A maintainer MUST be able to approve a candidate with a known dependency and license inventory.

### Non-functional Requirements

- **NFR-M10-01**: Exercise token rotation, expired epochs, upload traversal, oversized inputs and malformed model payloads.
- **NFR-M10-02**: Test corrupt/missing backup object, old fence values and partially restored storage.
- **NFR-M10-03**: Block public release on unresolved critical/high release findings or unapproved data/storage/security boundaries.

### Key Entities

See [feature entities](data-model.md).

## Success Criteria

### Measurable Outcomes

All three journeys pass against their declared fixtures. Each required race or failure branch has recorded evidence. No failed constitution gate or unresolved contract discrepancy remains.

## Assumptions

The development deployment uses trusted local workers, PostgreSQL and a durable local volume. Authorization and deployment requirements come from the [constitution](../../.specify/memory/constitution.md).
