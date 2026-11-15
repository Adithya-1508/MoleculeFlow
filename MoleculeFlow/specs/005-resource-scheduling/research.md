# Research: Resource-aware scheduling

**Decision**: Use hard resource filters and tenant caps before scoring. Scan at most 64 eligible candidates with a rotating cursor. Rotate eligible tenants and use configured priority tiers inside each tenant, with an age override after 300 seconds. Within eligible tier choose minimum nonnegative slack when a profile exists, else FIFO fallback. Tie by enqueue time and job ID.

**Rationale**: Match ready jobs to approved worker resources, then compare FIFO and deadline policies without weakening fairness or correctness. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: Global push placement adds coordination and retries. FIFO is the control. Plain EDF ignores shape-dependent service time.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
