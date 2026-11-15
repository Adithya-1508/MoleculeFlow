# Phase 0.1 verification

Run on 2026-11-15 against the local working tree. Git HEAD is the unborn
main branch. The archived [verification status](../architecture/verification-status.md)
and [independent review](../architecture/review.md) provided the available
Phase 0 baseline. The separately referenced audit report was unavailable in the
supplied attachment and planning tree.

## Executed planning checks

The planning validation command exited 0.

| Check | Observed |
|---|---|
| OpenAPI 3.1 | Structural validation passed with 18 unique operation IDs. |
| Schemas and references | Seven Draft 2020-12 documents passed. All 32 component definitions matched and 296 reference occurrences resolved. |
| Examples | Ten indexed fixtures passed 24 validations across supported representations. Twelve intentional negative checks rejected invalid renewal events. |
| Lifecycle and events | Six states, eight transition rules and nine event types agreed with the event contract and schema representations. |
| Traceability | All 66 requirement–task–test–evidence mappings verified across 33 tasks and 11 milestones. |
| Local references | Checked 595 local link occurrences across 114 Markdown documents. Zero authored link failures and four explicitly scoped vendored exceptions. |
| Repository and harness | Verified 33 pinned artifact hashes and Git attributes, nine generated skill files, three generated metadata files, the Apache license, and 12 locked skill files. Git has an empty index and zero remotes. |

Structural validation used openapi-spec-validator 0.7.2. Schema fixtures
used Draft 2020-12 with format checking across the OpenAPI components, the
schema bundle and applicable standalone schemas. Negative renewal examples
omitted each required renewal field and supplied an invalid timestamp.
Traceability matched both directions across specs, tasks, quickstarts,
feature CSVs and the central matrix. Local link checks included Markdown
fragments and the [explicit vendored exceptions](../architecture/verification-status.md#vendored-readme-exceptions).

The original 33 artifacts matched the pinned source archive and recorded
digests. Generated Codex skill files were checked against the scaffold
registry. The Apache license had SHA-256
CFC7749B96F63BD31C3C42B5C471BF756814053E847C10F3EB003417BC523D30.
Existing locked skills were checked for file presence. The license was
fetched from the [Apache Software Foundation](https://www.apache.org/licenses/LICENSE-2.0.txt).

## Spec Kit analysis report

The CLI from revision 979b0a3c1277283371c9901ad0eed04b64a99997 identified
itself as 1.4.1.dev0. The scaffold command used specify init with
--integration codex, --script py and --offline, targeting a temporary
directory. The pinned CLI rejected the initial --no-git flag with
“No such option: --no-git.” The successful invocation used no Git extension,
and the scaffold contained no .git directory.

The generated read-only speckit-analyze workflow was followed in the current
Codex session. Its Python prerequisite command, shown below with the local
launcher path redacted, exited 0 and resolved specs/001-foundation. The
constitution, spec, plan and tasks were reviewed after reconciliation.
There was no .specify/extensions.yml, so no analysis hooks were configured.
No separate Codex agent was started.

~~~powershell
$env:SPECIFY_FEATURE_NO_PERSIST = '1'
& '<UV_MANAGED_PYTHON_312>' .specify/scripts/python/check_prerequisites.py --json --require-spec --require-tasks --include-tasks
~~~

| Requirements | Task | Test | Coverage |
|---|---|---|---|
| FR-M0-01, NFR-M0-01 | T001 | TEST-M0-01 | Repeat locked setup, reject missing lock/runtime and unbounded defaults |
| FR-M0-02, NFR-M0-02 | T002 | TEST-M0-02 | Validate references and fixtures and retain an intentional failure |
| FR-M0-03, NFR-M0-03 | T003 | TEST-M0-03 | Restart persistence, readiness, interrupted migration and concurrent runners |

Six requirements map to three tasks and three independent tests, for
100% planned coverage. All tasks map to requirements. The acceptance
scenarios agree between the spec and task list. No critical or high
specification findings, conflicting duplicates, or constitution conflicts
were found in this M0 pass. Runtime gates remain open.

| ID | Category | Severity | Location | Finding and next step |
|---|---|---|---|---|
| A1 | Ambiguity | Medium | NFR-M0-01, T001 | The exact per-setting bounds for rejecting unbounded defaults are open. Define those values with the settings contract and positive/negative tests during T001. |
| A2 | Underspecification | Low | T003 plan and quickstart | The migration runner, numeric lock timeout and memory sample interval remain implementation choices. Record the chosen runner, recovery commands and measurement settings in T003 evidence. |

## Environment and unresolved items

| Probe | Observed |
|---|---|
| python, direct managed launcher | PATH Python 3.11.6. The direct Python 3.12 launcher reported 3.12.13 and ran the Spec Kit helper. |
| uv, Git, Node, Codex | 0.11.17, 2.41.0.windows.3, 24.11.1, 0.169.0-alpha.11.1 respectively |
| WSL | Version 2.6.1.0, kernel 6.6.87.2-1, default version 2. Outside-sandbox wsl -l -v listed only docker-desktop in Stopped state. |
| Docker and Compose | Docker client 29.1.3, Compose v2.40.3-desktop.1, context desktop-linux. docker info exited 1 both inside and outside the sandbox. Named pipe dockerDesktopLinuxEngine was missing. |
| Resource snapshot | 7.84 GiB total Windows memory, approximately 0.77 GiB available during the check, 164.15 GiB free on C:. The host disk meets the initial 10 GiB floor. No user .wslconfig was found. WSL2 cap and combined service peak remain unverified. |
| RTK | 1.2.0 via the WinGet full path. A direct RTK Git status and uncompressed Git status both exited 0. RTK was absent from the execution PATH, so automatic command lookup is unverified. |
| Context Mode | 2.2.0 CLI and MCP connection confirmed. Doctor D2 failed on Node 24.11.1 with minimum 24.15.0. D5 reported untrusted hooks and a prior NODE_TOO_OLD error. |
| Project skills | Nine ECC and three Superpowers SKILL.md files matched the installed lock inventory. Ponytail full was active. Find Skills was present in the user skill directory. |

- **High for local M0 acceptance.** Start Docker Desktop and verify the Linux
  engine, confirm the 3 GiB WSL2 cap, and provide an approved Linux or WSL2
  Python 3.12 environment if running T001 acceptance locally. Measure combined
  service memory in T003. The host snapshot alone does not demonstrate feasibility.
- **Medium for harness automation.** Update Node to a supported version if
  using Context Mode hooks, then check Codex hook trust and rerun the doctor.
- **Low.** RTK automatic PATH lookup and the Windows python3 alias are
  unavailable in this session. Direct executable paths worked. The python3
  version probe entered the Python Install Manager, failed runtime discovery,
  and reported an automatic self-update to 25.0.
- **Low.** The pinned upstream README has four documented missing relative
  references to three omitted files. The scope of the exception is that README.

## Files created or modified

- Root AGENTS.md, .gitignore, .gitattributes and LICENSE. Initialized only
  the root .git directory.
- MoleculeFlow README.md, TRACEABILITY.md and .specify/memory/constitution.md.
- Spec Kit selection and Codex metadata in .specify/feature.json,
  .specify/init-options.json, .specify/integration.json and
  .specify/integrations/codex.manifest.json. Imported the nine
  .agents/skills/speckit-*/SKILL.md files listed in that manifest.
- contracts/events.md, worker-protocol.md, versioning.md, openapi.yaml,
  all seven contracts/schemas JSON Schema documents, and the example index
  plus lease-renewed-event.json.
- docs/adr/0001-postgresql-pull.md, docs/architecture/{data-model,decisions,verification-status}.md,
  docs/reliability/{protocol.md,state-machine.yaml,fault-matrix.md},
  docs/performance/verification.md and docs/operations/{development,implementation-status,phase-0.1-verification}.md.
- specs/001-foundation/{data-model,plan,quickstart,spec,tasks}.md, traceability.csv,
  contracts/README.md and checklists/requirements.md. specs/003-worker-execution/
  {plan,quickstart,spec,tasks}.md and traceability.csv. specs/004-recovery/
  {quickstart,spec,tasks}.md and traceability.csv. specs/010-benchmarks/quickstart.md.
