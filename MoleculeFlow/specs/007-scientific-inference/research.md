# Research: Scientific model integration

**Decision**: Implement versioned adapter lifecycle, pinned model and weights, immutable provenance, local validated input/MSA artifacts and independent science checks. Use Boltz-2 as the first optional real adapter, structure prediction only by default. External MSA is disabled. Begin with one item and a bounded public fixture.

**Rationale**: Integrate a reproducible scientific adapter with a CPU mock baseline and evidence-based GPU certification. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: External MSA introduces egress and reproducibility concerns. Treat the public fixture and verified local MSA as part of the input.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
