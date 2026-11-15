# MoleculeFlow engineering instructions

Git and installed workspace skills live at this root. Run feature commands from
[the project directory](MoleculeFlow/README.md).

## Authority and scope

Apply this precedence within project work.

1. Explicit owner requirements.
2. [Ratified constitution](MoleculeFlow/.specify/memory/constitution.md).
3. Approved [decisions](MoleculeFlow/docs/architecture/decisions.md) and [contracts](MoleculeFlow/contracts/README.md).
4. Active Spec Kit feature specification and acceptance criteria.
5. Applicable repository AGENTS.md.
6. Relevant skill instructions.

Use the [roadmap](MoleculeFlow/ROADMAP.md), [traceability matrix](MoleculeFlow/TRACEABILITY.md)
and [implementation status](MoleculeFlow/docs/operations/implementation-status.md)
to find the authorized milestone and its evidence. Work within that milestone.
Phase 0.1 ends at planning and harness verification. Start T001 only after a
new owner instruction. T002 follows T001, T003 follows T002, and lifecycle
persistence begins in M1. Commits and pushes require explicit authorization.

## Engineering and evidence

- Use the approved Spec Kit spec, plan and tasks. Review and reconcile contracts
  before implementation. Keep OpenAPI, JSON Schemas, examples and traceability aligned.
- Use TDD for implementation and systematic debugging for failures. Exercise
  PostgreSQL transactions and races with real sessions. Preserve lock order,
  post-lock fencing and expiry checks, and transactional writes plus audit events.
- Verify against acceptance criteria before claiming completion. Record actual commands,
  exit codes, environment, and evidence references. Use the working-tree state
  when a revision is unavailable. Never invent measurements or verification results.
- Follow the [threat model](MoleculeFlow/docs/security/threat-model.md) and
  [CPU-only resource profile](MoleculeFlow/docs/operations/development.md).
  Validate at trust boundaries and keep dependencies minimal and justified.
- Search selectively with rg. Use RTK when supported and keep full failure output
  and exit codes accessible. Use Context Mode for targeted retrieval or large output.

## On-demand skills

Spec Kit owns the specification workflow. Use Ponytail lite or full for the smallest
complete change within all correctness gates. Activate Superpowers TDD, systematic
debugging and verification when applicable. Use the locked ECC skills for Python,
PostgreSQL, security, context boundaries, testing, Docker, migrations, API design,
and measured latency work when those concerns arise. Use Find Skills for on-demand
discovery. Preserve the skill lockfile and avoid duplicate planning or memory workflows.
