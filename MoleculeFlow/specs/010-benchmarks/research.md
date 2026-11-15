# Research: Performance benchmarking and reliability validation

**Decision**: Implement open-loop replay and fault runner with workload definitions from benchmarks/workloads.yaml. Store JSONL observations and derived reports. Execute correctness gates before performance conclusions. Separate held-out scheduling traces, CPU and certified GPU evidence, and deployment profiles.

**Rationale**: Produce repeatable comparative results and independent fault evidence for the implemented platform. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: A closed-loop load generator hides pressure when service slows. Unpaired traces make performance comparisons noisy.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
