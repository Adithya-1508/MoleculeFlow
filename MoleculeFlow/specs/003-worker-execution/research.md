# Research: Distributed worker execution

**Decision**: Implement private worker endpoints and a pull supervisor with one slot. Persist session, receipt, attempt and lease in a short transaction. Enforce fences before publication from the first worker slice. Run timed, bounded mock process and publish only verified staged artifacts.

**Rationale**: Execute CPU mock work in isolated processes with fenced result publication. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: Push assignment increases handling for workers that disappear before receiving work. Allowing workers to publish directly bypasses fencing.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
