# Contract scope: Kubernetes deployment and scaling

Package API, worker and reaper as separate Deployments from one pinned package. Use a migration Job, runtime secrets, readiness/liveness, resource limits, private service networking and PVC single-API mode. Multi-API mode requires verified shared storage. GPU workers request one device from approved device plugin.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
