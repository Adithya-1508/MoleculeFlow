# Contract scope: Performance benchmarking and reliability validation

Implement open-loop replay and fault runner with workload definitions from benchmarks/workloads.yaml. Store JSONL observations and derived reports. Execute correctness gates before performance conclusions. Separate held-out scheduling traces, CPU and certified GPU evidence, and deployment profiles.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
