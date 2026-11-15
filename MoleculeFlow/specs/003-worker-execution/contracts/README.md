# Contract scope: Distributed worker execution

Implement private worker endpoints and a pull supervisor with one slot. Persist session, receipt, attempt and lease in a short transaction. Enforce fences before publication from the first worker slice. Run timed, bounded mock process and publish only verified staged artifacts.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
