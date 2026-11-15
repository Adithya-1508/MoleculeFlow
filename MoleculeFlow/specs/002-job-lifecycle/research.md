# Research: Durable job lifecycle

**Decision**: Use a short transaction for submission, tenant quota, idempotency key and initial event. Store verified input bytes before referencing them. Validate model/version and canonicalize normalized requests. Keep submit/status/cancel API worker-independent. Use the canonical OpenAPI.

**Rationale**: Accept and query a durable job and cancel queued work under authenticated tenant identity. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: A queue-first or in-memory acknowledgment can lose accepted jobs. SQLite tests cannot establish PostgreSQL lock behavior.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
