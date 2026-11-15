# Data Model: Distributed worker execution

Worker session owns a claim receipt and active attempt. An attempt has current job fence and lease. Candidate artifacts point to the attempt. A result pins its manifest and verified artifacts.

See [canonical relations](../../docs/architecture/data-model.md) and [transition guards](../../docs/reliability/protocol.md).
