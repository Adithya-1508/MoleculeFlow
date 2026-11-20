# Verification status

Planning artifact validation checks syntax, local references, fixture schemas, requirement-to-task mapping and upstream file digests. M0 and M1 have implementation evidence in their [M0](../operations/m0-acceptance.md) and [M1](../operations/m1-acceptance.md) acceptance assessments. M2–M10 remain planned. The independent review assesses design assumptions and failure interleavings. It cannot establish runtime safety, GPU fit, storage durability or benchmark results.

Record runtime evidence per milestone in a versioned report with commit, commands, test IDs, environment, actual results and known gaps. Keep hardware-dependent results separate from simulations. Failed design alternatives and benchmark misses remain part of the evidence.

The repository includes design contracts and a declarative state machine. The planned integration and fault tests must execute against real PostgreSQL transactions, independent worker processes and the selected storage implementation. Review evidence should cite the immutable build revision and exact deployed configuration.

See the [implementation status](../operations/implementation-status.md) for current results.

## Historical archive checks

Validated OpenAPI 3.1, seven JSON Schema documents, nine examples against both schema representations, six lifecycle states, all local author-document links, and 66 requirement-to-test mappings across 11 milestones. Checked upstream files against their recorded SHA-256 digests.

## Vendored README exceptions

The [upstream README](upstream/README.md) is preserved byte for byte. The archive contains no copy of three upstream documents. Local link validation exempts only these targets in that README.

- ./CODE_OF_CONDUCT.md
- ./CONTRIBUTING.md
- ./CONTRIBUTING.md#does-spec-kit-use-spec-kit
- ./spec-driven.md
