# Research: Repository foundation

**Decision**: Python 3.12 lockfile, lint, type checking, pytest and contract validators. PostgreSQL in a named Compose volume with a bounded pool. CI jobs for static, schema and PostgreSQL smoke checks. Record elapsed and peak memory on 8 GB Windows/WSL2. Use optional profiles for GPUs and observability.

**Rationale**: Reproduce a low-memory development environment and validate planning contracts before coding. The feature uses the one transactional authority and separately tests process-level failure. See [decision register](../../docs/architecture/decisions.md).

**Alternatives considered**: A full Kubernetes stack for first development would test a later deployment topology at the cost of memory and setup time. Floating dependencies make bootstrap failures hard to reproduce.

**Verification**: [quickstart](quickstart.md) and [protocol research](../../docs/reliability/protocol.md).
