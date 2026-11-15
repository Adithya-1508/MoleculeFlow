# Data Model: Durable job lifecycle

Tenant owns input artifacts and jobs. Submission key points to a single immutable request hash and job. Initial QUEUED event is written with the job. M1 permits queued cancellation only.

See [canonical relations](../../docs/architecture/data-model.md) and [transition guards](../../docs/reliability/protocol.md).
