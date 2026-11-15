# Contract scope: Observability and operational tooling

Preserve structured logs and DB events from earlier milestones. Instrument API, claim, renew, worker, artifact and reaper spans with OpenTelemetry. Use links across asynchronous stages and bounded metric dimensions. Prometheus and Grafana run in an optional profile. Operational alerts use queue age, expiry and publish failures.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
