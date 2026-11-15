# Research: Security hardening and release readiness

**Decision**: Run threat-model abuse tests, credentials rotation and least-privilege deployment checks. Generate SBOM and image provenance. Sign candidate artifacts if owner approves a signing identity. Review model/checkpoint, fixture and code licensing. Default deployment remains private.

**Rationale**: Deliver a candidate with scoped access, hardened dependencies, an exercised restore and explicit deployment limits. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: Public exposure before abuse tests and restore drills widens the trust boundary without verified controls.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
