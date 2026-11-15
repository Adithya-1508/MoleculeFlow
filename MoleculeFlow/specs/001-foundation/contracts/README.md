# Contract scope: Repository foundation

Python 3.12 lockfile, lint, type checking, pytest and contract validators. PostgreSQL in a named Compose volume with a bounded pool. CI jobs for static, schema and PostgreSQL smoke checks. Record elapsed and peak memory on 8 GB Windows/WSL2. Use optional profiles for GPUs and observability.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone. T003 follows the [migration readiness contract](../data-model.md#migration-and-readiness).
