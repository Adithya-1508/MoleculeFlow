# Scientific adapter contract v1

Status: design contract, not application code. Implement under `src/moleculeflow/adapters/` after the durable worker protocol is accepted. [Scientific feature](../specs/007-scientific-inference/spec.md) and [worker protocol](worker-protocol.md) own deployment and lifecycle boundaries.

## Interface and lifecycle

| Operation | Inputs | Output and required behavior |
|---|---|---|
| validate_input | Verified immutable artifact descriptors; normalized model-specific config | Parsed safe input descriptor, shape bucket, warnings; reject malformed/oversized inputs before inference |
| estimate_resources | Shape descriptor, model/runtime/device profile ID | CPU millicores, host bytes, GPU count and VRAM envelope; unknown or out-of-profile shapes are explicitly unsupported |
| load | Pinned model package digest, verified weight digests, device identity, runtime manifest | Ready handle; load only operator-approved local packages, never a user-selected Python import/path |
| infer_batch | Ordered `(job_id, attempt_id, inputs, config, seed)` items; cancellation handles | One keyed outcome per item; preserve identity under reordering; no external side effects |
| validate_output | Input descriptor, candidate files, scientific validator version | Typed PASS/FAIL and summary; reject malformed, missing or nonfinite output; scientific plausibility is distinct from formatting validity |
| unload | Loaded handle | Release references, synchronize work and exit child if allocator cleanup is uncertain |

A supervisor owns process lifetime and lease renewals. Adapter execution cannot block API or lease renewal loops. A model handle belongs to one process and one physical device. The first implementation may use one child per cohort; warm retention is optional only after cleanup and memory plateau tests pass. Child environment receives no DB credentials or public tenant token. Outputs stay in a rooted attempt workspace; symlinks and traversal are rejected. Read-only input materialization is checksum verified.

## Capability manifest

ModelVersion binds model package/weights digest, adapter digest, runtime/image digest, configuration schema ID, input/output media types, per-shape limits, supported hardware classes, max runtime, license metadata and batch capability. `supports_batch=false` implies max_batch_size=1. Enabling batching requires independent per-item outputs, same-tenant/config/shape grouping, cancellation behavior, OOM behavior and measured memory envelopes. Directory iteration is not evidence of tensor batching. Profiles are specific to model, runtime, hardware and shape; changing any invalidates reuse.

## Deterministic mock

Model name `mock-sha256-v1`; CPU only; config schema [MockConfig](schemas/mock-config.schema.json). Normalize config to `algorithm=sha256-input-v1, iterations=1`, seed0 unless supplied. Input order is significant. For each item, concatenate the UTF-8 string `MoleculeFlow/mock/v1\n`, then for each input its lowercase ASCII SHA-256 followed by `\n`. Compute SHA-256 over those bytes. Repeat hashing the previous raw32 digest bytes for each remaining iteration. Output UTF-8 JSON with keys `algorithm`, `digest`, `iterations` serialized by RFC8785, no newline. Seed is recorded but does not alter this mock. This permits independent known-answer tests, order-change tests and batch-vs-single byte equality. Synthetic sleeping for benchmark durations belongs to a separately identified benchmark adapter/config, never hidden inside this mock.

Mock output is `application/json`; result name `prediction.json`. Tests cover empty bytes, Unicode input bytes, ordering of multiple inputs, one versus eight batch members, cancellation of one member, and digest mismatch. No scientific validity is inferred from the mock.

## Boltz adapter boundary

Start with an explicitly pinned open-source Boltz model/version, verified model weights, and frozen input bundle. The operator chooses a permitted license and confirms weights/data/tool dependencies. YAML inputs and supplied MSAs/templates are registered artifacts, not arbitrary filesystem pointers. External MSA calls are disabled by default. Output includes structure files and model confidence/affinity outputs only when supported by the selected upstream model and invocation; do not conflate predicted confidence with experimental accuracy.

Initial max_batch_size=1. Hardware feasibility must be profiled on the actual GPU and bounded input shapes; no universal VRAM minimum is assumed. Record seed, framework/CUDA/driver versions, device class, numerical precision, algorithm settings, input/MSA/template digests and upstream package/weight versions. A same-manifest rerun provides traceability; bitwise GPU reproducibility is not guaranteed. Validation checks parseability, expected chain/residue/atom identifiers, finite coordinates and required confidence fields. Domain-specific scientific thresholds and fixture tolerances require expert approval before they become release gates.

## Failure boundaries

Input/config validation failures are nonretryable. Transient storage errors are infrastructure failures. Deterministic adapter errors and OOM fail terminally in v1; OOM also invalidates the resource profile. Worker shutdown or lease loss may cause duplicate compute but stale publication is rejected. Adapter-generated filenames are normalized and bounded; arbitrary executables, serialized pickles from tenants and untrusted plugins are outside v1.
