# Contract scope: Dynamic batching and inference optimization

Keep batch size one as baseline. Enable mock/certified models only. Batch key covers tenant, adapter/runtime/model digests, normalized execution config, shape and device class. Cap size at eight and gather wait at 25 ms. Admit each candidate only under memory and deadline profile estimates. Release every DB lock while waiting.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
