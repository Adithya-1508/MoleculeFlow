# Research: Kubernetes deployment and scaling

**Decision**: Package API, worker and reaper as separate Deployments from one pinned package. Use a migration Job, runtime secrets, readiness/liveness, resource limits, private service networking and PVC single-API mode. Multi-API mode requires verified shared storage. GPU workers request one device from approved device plugin.

**Rationale**: Deploy and scale supervised workers on Kubernetes while preserving drain, recovery and shared artifact correctness. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: Per-inference Jobs offer isolation but add scheduling, startup and state sync. Deployments scale supervisors while PostgreSQL keeps job authority.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
