# Data Model: Fault tolerance and recovery

Expired attempt becomes closed and releases logical authority. A retry persists available_at and attempt limit. Tombstoned artifact is ineligible for publication and remains tracked until deletion completes.

See [canonical relations](../../docs/architecture/data-model.md) and [transition guards](../../docs/reliability/protocol.md).
