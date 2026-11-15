# Research: Dynamic batching and inference optimization

**Decision**: Keep batch size one as baseline. Enable mock/certified models only. Batch key covers tenant, adapter/runtime/model digests, normalized execution config, shape and device class. Cap size at eight and gather wait at 25 ms. Admit each candidate only under memory and deadline profile estimates. Release every DB lock while waiting.

**Rationale**: Group compatible mock jobs into bounded cohorts while preserving independent job identity, cancellation and result publication. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: A fixed-window batch is easy to compare. Continuous batching is adapter-specific and unsuitable without a compatible runtime.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
