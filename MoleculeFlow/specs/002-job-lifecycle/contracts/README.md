# Contract scope: Durable job lifecycle

Use a short transaction for submission, tenant quota, idempotency key and initial event. Store verified input bytes before referencing them. Validate model/version and canonicalize normalized requests. Keep submit/status/cancel API worker-independent. Use the canonical OpenAPI.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
