# Contract scope: Fault tolerance and recovery

Run independent reaper using same DB transition module. Guard expiry by database time after locking. Bound recovery sweeps and jittered backoff. Use candidate tombstones and durable delete retries. Validate safety with deterministic and real DB interleavings.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
