# Research: Fault tolerance and recovery

**Decision**: Run independent reaper using same DB transition module. Guard expiry by database time after locking. Bound recovery sweeps and jittered backoff. Use candidate tombstones and durable delete retries. Validate safety with deterministic and real DB interleavings.

**Rationale**: Recover expired work, bound retries, and handle partial failures without invalid publication. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: Broker redelivery does not resolve authority over publication. A reaper that resets state without an expiry check can overwrite a valid renewal.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
