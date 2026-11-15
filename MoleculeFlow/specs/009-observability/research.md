# Research: Observability and operational tooling

**Decision**: Preserve structured logs and DB events from earlier milestones. Instrument API, claim, renew, worker, artifact and reaper spans with OpenTelemetry. Use links across asynchronous stages and bounded metric dimensions. Prometheus and Grafana run in an optional profile. Operational alerts use queue age, expiry and publish failures.

**Rationale**: Trace a job from durable admission through worker attempts and diagnose failures without exposing sensitive inputs. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: Logging-only hides stage latency and saturation. Synchronous trace export couples the execution path to telemetry availability.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
