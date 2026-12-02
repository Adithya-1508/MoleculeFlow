# Environment and operations profiles

| Profile | Intended use | Budget estimates and components |
|---|---|---|
| A Windows 11 minimal | M0–M5 CPU work and unit/integration checks | Initial WSL2 memory cap of 3 GiB to leave host headroom. Compose API, PostgreSQL, one CPU supervisor, optional reaper. Target service RAM under 2 GiB combined, with 10 GiB free disk initially. These budgets are measured in M0. |
| B Optional GPU | M6 one approved device and bounded fixtures | First record GPU model, VRAM, driver, WSL2 device access, free disk and runtime. Use a separate image and preloaded model cache. Increase WSL memory only if host headroom allows. No universal VRAM floor is asserted. |
| C Kubernetes validation | M7 CPU cluster and separate GPU smoke | Use CI or another host with roughly 16 GiB RAM and 4+ logical CPUs for the full CPU cluster exercise. Start with one node and a single PVC-bound API. GPU validation requires a node with working device plugin and certified profile. |
| D Production reference | M10 operational design | Size from M9 and the intended concurrency. TLS ingress, independent database and artifact durability, dedicated workers, private metrics, restore procedures. |

Run heavy tools one at a time on the 8 GB host. Keep source and named volumes in the Linux filesystem when using WSL2. Disable Prometheus, Grafana, Collector, Kubernetes, GPU runtime and real model downloads in the minimal profile. If local headroom is inadequate, run PostgreSQL and one mock supervisor alone and run fault matrices on Linux CI.

## T001 CPU-only bootstrap

Use CPython **3.12.13** and uv **0.11.17**. Run from `MoleculeFlow/` in a
clean source tree with `uv.lock` present. For acceptance, use Linux or a WSL2
development distribution. Install the pinned [uv release](https://github.com/astral-sh/uv/releases/tag/0.11.17)
and make an existing CPython 3.12.13 interpreter available on `PATH` as
`python3.12`. If needed, provision the interpreter with `uv python install 3.12.13`
and use the path reported by `uv python find 3.12.13` in the sync command.

```sh
uv --version
python3.12 --version
uv sync --locked --all-groups --no-python-downloads --python "$(command -v python3.12)"
```

On Windows PowerShell, set `$python312` to the absolute path of the installed
CPython 3.12.13 executable. Verify the path with `& $python312 --version`, then
run `uv sync --locked --all-groups --no-python-downloads --python $python312`.
Preserve a failed exit status and stop before running checks. The locked sync
rejects a missing or stale `uv.lock` and rejects an explicitly selected
interpreter outside the supported version.

After a successful sync, run these checks in either shell.

```text
uv run --no-sync ruff check .
uv run --no-sync ruff format --check moleculeflow scripts tests
uv run --no-sync mypy
uv run --no-sync pytest -m m0 tests/unit
uv pip list --format freeze
```

For TEST-M0-01, repeat the bootstrap and checks in two independent clean source
trees with fresh virtual environments on the same platform. Compare the sorted
installed version lists, record the SHA-256 of `uv.lock`, and capture host
memory and free disk before setup. Platform-specific dependencies can differ
between Windows and Linux. In disposable copies, repeat the sync with `uv.lock`
absent and with an explicit, installed unsupported interpreter. Both must fail.

Pydantic 2.14.3 validates local settings. Ruff 0.15.12, mypy 2.0.0, and pytest
9.0.3 are locked development tools. The CPU-only profile has these environment
overrides, read when the application loads settings.

| Variable | Default | Allowed values |
|---|---|---|
| `MOLECULEFLOW_PROFILE` | `cpu` | `cpu` |
| `MOLECULEFLOW_MAX_PROCESSES` | `1` | Integer 1–4 |
| `MOLECULEFLOW_OPERATION_TIMEOUT_SECONDS` | `30` | Integer 1–300 |

These bounds validate configuration inputs. The foundation runs lint, type
checks and unit tests without starting services. Use the T003 Compose
verification below for the full M0 suite and PostgreSQL service measurements.

## Opt-in developer tools

The hooks use the pinned Python environment above. Use a standalone Git clone
on native WSL2 ext4 for the performance reference. Windows Git Bash is supported
with its own pinned Windows environment and may take longer. Start at the Git
root, which contains the `MoleculeFlow/` project directory.

### Verify and place the binaries

Download Lefthook 2.2.2 and Delta 0.21.2 from their release pages. Compare the
artifact SHA-256 with the matching row before extracting or copying it.

| Artifact | SHA-256 |
| --- | --- |
| [Lefthook 2.2.2](https://github.com/evilmartians/lefthook/releases/tag/v2.2.2), Linux x86-64 binary | `4fbf89eb7748c6aed84d833ee1a29edac48fae614468ca9a82896ec32f2800b6` |
| Lefthook 2.2.2, Windows x86-64 executable | `d45842ed8c7c3d8931f779a6d7eb819cdd12251bdf9ff447352c975d6fcb5b7f` |
| [Delta 0.21.2](https://github.com/dandavison/delta/releases/tag/0.21.2), Linux x86-64 GNU archive | `5d41046c4ada17e7d080e1e5dbbd46544146bb5597e2ab56881a8c594272cd06` |
| Delta 0.21.2, Windows x86-64 MSVC archive | `494af2013670f0304320d5e3ab5496274e5dd95cb1ce442181e3ce677f56af3d` |

Use `sha256sum` in Bash or `Get-FileHash -Algorithm SHA256` in PowerShell.
Lefthook publishes `lefthook_checksums.txt`. Verify its assets against the
signed release with `gh release verify-asset v2.2.2 PATH -R evilmartians/lefthook`.
The Delta release has GitHub asset digests. Extract only the Delta executable.
Keep each version in its own user directory, for example `lefthook-2.2.2/`
and `delta-0.21.2/` below `~/.local/share/moleculeflow/tooling/` on WSL or
`%LOCALAPPDATA%\MoleculeFlow\tooling` on Windows. Set executable permission
on Linux and check both tools' versions.

### Enable or remove the local hooks

Use the verified Lefthook executable for the current shell. For example, on
native WSL, from the Git root:

```bash
lefthook_bin="$HOME/.local/share/moleculeflow/tooling/lefthook-2.2.2/lefthook"
bash MoleculeFlow/scripts/check_git_hook.sh install "$lefthook_bin"
```

In Windows Git Bash, point `lefthook_bin` to the verified `lefthook.exe`,
for example `$(cygpath -u "$LOCALAPPDATA")/MoleculeFlow/tooling/lefthook-2.2.2/lefthook.exe`.
Use the same install command. The installer checks the executable SHA-256,
generates both launchers in a temporary Git repository with an isolated Git
configuration, then verifies the complete release-specific templates. It
normalizes line endings and the two legitimate executable-path references
before hashing. An unknown binary or template stops installation.

Lefthook 2.2.2 exposes `--no-stage-fixed` as a CLI option. The YAML
`stage_fixed: false` leaves Lefthook's partial-staging guard active. The two
validated launchers export `GIT_OPTIONAL_LOCKS=0` before invoking Lefthook,
set `LEFTHOOK_BIN` to the verified absolute path, and use this pre-commit call:

```sh
call_lefthook run --force --no-stage-fixed "pre-commit" "$@"
```

Pre-push uses `call_lefthook run --force "pre-push" "$@"` and forwards Git's
ref input. Both launchers use `--force` so Lefthook runs each job even when
its file discovery finds no changes. In particular, an up-to-date tracking
branch must not suppress checks for other refs supplied to pre-push. The
index guard relies on these launcher changes.
Use the project installer for reinstallations. A direct `lefthook install`
can regenerate the stock launchers, so resolve that manually before
reinstalling. Upgrades require new binary and template verification. Uninstall
the launchers with the checkout and binary that installed them before upgrading,
then install the revised launchers from the new checkout.

Each installed launcher requires the regular root `lefthook.yml` file. A
historical checkout without that file blocks hook dispatch, even for an empty
push stream or a tag or deletion update. Switch back to a tooling checkout to
uninstall, or uninstall before switching to historical source.

Hook checks use executables from an existing CPython 3.12.13 project environment
directly. Use the locked bootstrap above to prepare `MoleculeFlow/.venv` or
set `UV_PROJECT_ENVIRONMENT` to an approved existing environment. The hook
does not invoke uv to create or synchronize an environment.

Repeat installation with the same binary path to confirm ownership and keep
existing matching launchers byte-identical. The installer refuses custom
`core.hooksPath`, linked worktrees, and unrecognized pre-commit or pre-push
files. It refuses redirected ancestor directories, symlinks and junctions,
and linked hook files. On Linux it opens the directory chain without following
links and updates names relative to the pinned hooks descriptor. On Windows it
holds non-reparse directory handles without delete sharing. The setup
lock coordinates this installer. Avoid concurrent edits to hook files by other
processes under the same account.

It publishes complete launchers without replacing existing paths and checks
POSIX executability. Other hooks stay in place. On partial failure, inspect
the reported remaining hook state before retrying. A failed install attempts
to roll back launchers it published. Uninstall can be retried to remove the
remaining owned launchers. If installation left a lock after interruption,
verify no setup process is running before removing the empty
`moleculeflow-phase1.lock` directory from the Git hooks directory.

For rollback, run:

```bash
bash MoleculeFlow/scripts/check_git_hook.sh uninstall "$lefthook_bin"
```

Uninstall removes only byte-identical, owned launchers. It is safe to repeat.
Keep the original binary at its original path through rollback. Restore the
verified artifact there first if it has been moved or removed. If a launcher
has been edited by another tool, inspect and resolve it manually before
rerunning setup. After all checkouts are opted out, remove any unused versioned
binary directories you installed. The procedure has no pager setting to restore.

Commit checks read staged Python blobs and reject selected credential paths
before whitespace checks. Only the tracked `MoleculeFlow/.env.example` is
exempt from the environment-file path check. Pre-push compares migrations
000–003 on every outgoing branch tip against v0.2.0 using exact tree entries
with Git replacement objects disabled. Forward additions remain permitted.
Nonempty input must contain complete Git ref records. A configured hook
accepts an empty stream and validates tag and deletion record syntax before
skipping branch checks. It runs mypy and canonical contract validation once
on the current working tree. GitHub Actions verifies the actual pushed revision
and runs the PostgreSQL acceptance suite.

Delta is optional. Use it for a single command without changing Git settings:

```bash
git --no-pager diff | "$delta_bin" --paging=never
```

Set `delta_bin` to the verified executable for the current shell.

## T002 planning checks

From `MoleculeFlow/`, run these commands after the locked bootstrap.

```sh
uv run --no-sync python scripts/validate_contracts.py
uv run --no-sync pytest -ra tests/contract --junitxml=.tmp/check-results.xml
```

The validator checks OpenAPI 3.1, Draft 2020-12 schemas, contract examples
with format checking, lifecycle and event consistency, local links,
traceability, and pinned Spec Kit hashes. Resolution uses repository files
and registered schemas. A violation exits 1 and reports the artifact, rule,
and location on stderr. The optional positional argument points to a
disposable copy of the nested project with its workspace files alongside it.

## T003 PostgreSQL foundation

Use Ubuntu WSL2 for Windows acceptance. From `MoleculeFlow/`, verify the
Docker Linux engine, two CPUs, the 3 GiB WSL cap and at least 10 GiB of free
space on the physical Windows volume. Install the locked Python environment
with the T001 commands above. The pinned Compose image targets Linux amd64.

For a persistent local development database, create a private `.env` from
`.env.example`. Set independent random hex passwords for the owner and
readiness roles and a separate password if enabling the submission login.
Generate each with `openssl rand -hex 24`. Reuse the same credentials with
the same volume. Compose binds PostgreSQL to loopback.
The image provisions `moleculeflow_owner` as the local administration and
migration role. The app uses the separate `moleculeflow_readiness` login
with read access to the application ledger. Keep the owner DSN out of the
API process environment.

```bash
docker compose -f deploy/compose.yaml config --quiet
docker compose -f deploy/compose.yaml up -d --wait --wait-timeout 45 postgres
(
    . ./.env
    env -i HOME="$HOME" PATH="$PATH" \
        MOLECULEFLOW_DATABASE_DSN="postgresql://moleculeflow_readiness:${MOLECULEFLOW_READINESS_PASSWORD}@127.0.0.1:${MOLECULEFLOW_DB_PORT}/moleculeflow" \
        uv run --no-sync uvicorn moleculeflow.api:create_app --factory --host 127.0.0.1 --port 8000
)
```

In a second shell, run the checks and migration. Both launch commands load
credentials in a subshell and pass only the DSN for their respective role.

```bash
curl -i http://127.0.0.1:8000/healthz
curl -i http://127.0.0.1:8000/readyz
(
    . ./.env
    env -i HOME="$HOME" PATH="$PATH" \
        MOLECULEFLOW_MIGRATION_DSN="postgresql://moleculeflow_owner:${MOLECULEFLOW_DB_PASSWORD}@127.0.0.1:${MOLECULEFLOW_DB_PORT}/moleculeflow" \
        uv run --no-sync python -m moleculeflow.migrations
)
curl --fail-with-body http://127.0.0.1:8000/readyz
```

A fresh database returns HTTP 503 before migration even when Compose shows
healthy. After migration, readiness returns HTTP 200. The same migration
command can be rerun against an exact ledger. The migrator waits up to 10
seconds for a lock and limits statements to 12 seconds. A conflicting or
untracked ledger requires operator diagnosis and an explicit repair or
restore from a known good backup. For an existing compatible database,
provision the readiness role before running the migration. If the deployment
uses a local artifact directory, pass `MOLECULEFLOW_ARTIFACT_ROOT` as an
explicit assignment in the readiness `env -i` command.
Readiness then checks that the directory exists and the process has read,
write and traverse access. Connection acquisition is bounded to one second.
Readiness uses a nonblocking shared migration lock and an overall two-second
check budget. Use `docker compose -f deploy/compose.yaml down` to retain the
development volume while removing its container.

Run TEST-M0-03 independently of development data:

```bash
bash scripts/verify_postgres.sh -m m0
bash scripts/verify_postgres.sh tests/integration/test_bootstrap.py -k restart_persistence
```

Each invocation generates fresh credentials and an isolated Compose project,
assigns a free loopback port and leaves its own named volume after teardown.
The integration suite uses disposable databases within that project.
The harness validates Compose, prints the image and server versions and
writes the pytest output, database logs, configured resource limits and
timestamped Docker memory samples under `.tmp/moleculeflow-t003-*`.
Each Docker memory snapshot has a one-second pause before the next snapshot.
Use timestamps for the actual cadence, and report the maximum sampled
value for PostgreSQL, the sole Compose service. The HTTP tests drive the app
in the pytest process. Record WSL and physical host observations separately.

GitHub Actions runs the same Ruff, mypy and pytest gates on Ubuntu 24.04 and
retains the JUnit report. Pytest runs the canonical validator, injects
failures into temporary copies, and runs the T001 settings regressions.

## T101 durable submission

The migration command upgrades an exact version 000 database to 001. Back up
the volume before upgrading. An existing PostgreSQL volume does not rerun
Compose initialization. Before applying 001 to such a volume, provision the
cluster role as the database administrator and use the interactive psql
password prompt to provision its login if the API will accept submissions.

~~~sql
CREATE ROLE moleculeflow_submission NOLOGIN CONNECTION LIMIT 8;
-- Optional for a readiness-only installation. Set its password before enabling LOGIN.
\password moleculeflow_submission
ALTER ROLE moleculeflow_submission LOGIN;
~~~

On a fresh Compose volume, set a separate random
MOLECULEFLOW_SUBMISSION_PASSWORD in the private .env to provision the login.
Use that role for MOLECULEFLOW_DATABASE_DSN when enabling submission. It can
read the ledger and perform submission writes. Keep the owner DSN out of the
API process. Deployments using the readiness-only login keep read-only
readiness access. Migration 001 retains the migration 000 checksum and adds
physical schema verification for readiness.

Inject MOLECULEFLOW_TENANT_TOKENS as a secret JSON object keyed by independent
random bearer tokens of at least 32 characters. A tenant binding has role
tenant and a tenant_id UUID. An operator binding has only role operator and
cannot submit tenant jobs. Restart the API after rotation. Configure
MOLECULEFLOW_ARTIFACT_ROOT as a private local Linux volume and restrict writes
to the trusted storage producer. The submit endpoint checks the registered
artifact size and digest outside the write transaction and rechecks verified
metadata under PostgreSQL locks before commit.

T101 covers the deterministic mock configuration schema and uses test-only
fixtures for pre-registered inputs. Production input upload and retrieval are
T102. Model listing, job reads, and cancellation remain outside T101. The
existing Location URI identifies the job and becomes dereferenceable when the
job-read task ships.

Run the isolated acceptance suite with:

~~~sh
bash scripts/verify_postgres.sh -m m1
bash scripts/verify_postgres.sh
~~~

## T102 input storage

Use a dedicated service-owned Linux-local artifact root with hard links,
directory locks and directory fsync. Mount the same root into every local API
process and the reconciler. Keep 10 GiB free on the physical host. The
upload check requires 10 GiB plus the charged sizes of unreclaimed
reservations. Published bytes already occupy filesystem blocks. Readiness
checks room for one maximum-sized input above the floor. For a WSL2 or Docker
virtual disk, check the physical host separately. See
[ADR 0003](../adr/0003-input-artifacts.md) for the durability envelope.

Configure the separate `MOLECULEFLOW_ARTIFACT_DATABASE_DSN` with the
`moleculeflow_artifact` role. For an existing deployment, provision that role
using its operator-managed password before running migration 002. For a fresh
Compose volume, set `MOLECULEFLOW_ARTIFACT_PASSWORD` at initialization.
Set `MOLECULEFLOW_RECONCILER_PASSWORD` for a separate reconciler login.
Before applying migration 002 to an accepted T101 database, an operator
with role-management authority provisions `moleculeflow_reconciler` with
a connection limit of two and its own managed password. Use the same
provisioning before migration if the initial Compose volume predates the
reconciler role. Migration 002 grants the role only the cleanup permissions.
Use the same shared settings for every API process serving the database.
The first committed reservation pins the input size, tenant bytes, tenant
reservations, global reservations, global bytes, writer timeout and cleanup
grace in that order. Operators can preseed those seven integers in the
owner-controlled `moleculeflow.input_admission_policy` table. A process with
a mismatched policy fails readiness and new uploads. Completed replay keeps
its existing identity. Change a pinned policy only as a database-owner
maintenance operation with artifact admission stopped. Existing writer
deadlines and cleanup eligibility are stored per receipt. Upload and download
stream counts and I/O chunk size remain process-local.
A tenant is subject to the lower of the operator default and the tenant
row's `max_artifact_bytes`. Each API process uses a pool of at most two
artifact connections alongside the existing two submission connections.

| Setting after `MOLECULEFLOW_` | Default |
|---|---:|
| `MAX_INPUT_BYTES` | 67108864 |
| `TENANT_ARTIFACT_BYTES` | 536870912 |
| `TENANT_UPLOAD_RESERVATIONS` | 2 |
| `GLOBAL_UPLOAD_RESERVATIONS` | 4 |
| `UPLOAD_STREAMS` | 2 |
| `DOWNLOAD_STREAMS` | 2 |
| `ARTIFACT_CHUNK_BYTES` | 131072 |
| `GLOBAL_ARTIFACT_BYTES` | 4294967296 |
| `ARTIFACT_TIMEOUT_SECONDS` | 120 |
| `ARTIFACT_CLEANUP_GRACE_SECONDS` | 86400 |

Launch each process with an explicit environment. The readiness-only
command above receives its read-only DSN. A submission-only launch passes
the submission DSN, tenant tokens and root. To enable tenant artifact HTTP
routes, add only the artifact DSN to the submission environment.

```bash
env -i HOME="$HOME" PATH="$PATH" \
    MOLECULEFLOW_DATABASE_DSN="$MOLECULEFLOW_DATABASE_DSN" \
    MOLECULEFLOW_ARTIFACT_DATABASE_DSN="$MOLECULEFLOW_ARTIFACT_DATABASE_DSN" \
    MOLECULEFLOW_TENANT_TOKENS="$MOLECULEFLOW_TENANT_TOKENS" \
    MOLECULEFLOW_ARTIFACT_ROOT="$MOLECULEFLOW_ARTIFACT_ROOT" \
    uv run --no-sync uvicorn moleculeflow.api:create_app --factory --host 127.0.0.1 --port 8000
```

Pass the operator-managed `MOLECULEFLOW_RECONCILER_DATABASE_DSN` only to
the bounded cleanup command. Keep the reconciler password and any credential
file readable only by the operator and reconciler process. With no reconciler
DSN, the command exits with a configuration error.

```bash
env -i HOME="$HOME" PATH="$PATH" \
    MOLECULEFLOW_RECONCILER_DATABASE_DSN="$MOLECULEFLOW_RECONCILER_DATABASE_DSN" \
    MOLECULEFLOW_ARTIFACT_ROOT="$MOLECULEFLOW_ARTIFACT_ROOT" \
    uv run --no-sync python -m src.moleculeflow.artifacts.reconcile
```

For disposable databases created from the obsolete pre-merge migration 002,
recreate the database and its test artifact root together. For a retained
fixture, restore the matching 001 database and volume snapshot before
running the current migrator.

## T103 job query and cancellation

Run the migrator through 003 before starting the API. The migration runner
rejects the obsolete PR #9 review checksum. Restore a matching 002 database and
artifact snapshot for retained fixtures, or recreate disposable fixtures,
before applying the corrected migration. Resolve unexpected default
function grants and role inheritance or `SET ROLE` access to cancellation
before retrying. The migrator and readiness report privilege drift without
changing operator-managed grants.

Preserve the same operator-provisioned Fernet key across replica and process
restarts. Use
the pinned library's `Fernet.generate_key()` during secret provisioning
and write the result directly to a private secret store. Pass it only to
the API through `MOLECULEFLOW_CURSOR_KEY`, alongside the existing API
assignments in the isolated launch environment. Missing or invalid keys
return `503 STORAGE_UNAVAILABLE` for job listing. An API used for submission
or readiness can run without pagination. Changing the key invalidates
outstanding cursors. Disable access logs or redact query strings in
proxies and request collectors.

For each enabled model, configure `name`, `version`, `license_id`,
`supports_batch`, and `max_batch_size` in operator-owned `models.manifest`.
Use the model's actual metadata and license. An enabled entry with missing
or invalid metadata makes the catalog return `503 STORAGE_UNAVAILABLE`
until corrected. Detailed validation input is excluded from diagnostics.

## T201 worker registration and claiming

Before upgrading a retained 003 database, provision
`moleculeflow_worker_api` with a separate login and connection limit of eight.
Fresh Compose instances create the role during initialization. Give it a
password through `MOLECULEFLOW_WORKER_API_PASSWORD` on fresh Compose instances.
The owner runs the migrator through 004. Configure
`MOLECULEFLOW_WORKER_DATABASE_DSN` only in the API process. Supervisors use
worker bearer credentials and have no PostgreSQL login.

The API login can read the migration ledger and execute the two guarded
worker routines, `register_worker` and `claim_worker`. The migration owner
owns those routines and the authority tables. Keep that owner credential
outside runtime services. A database carrying the original unmerged 004
checksum needs a matching validated 003 database and artifact snapshot for
upgrade, or recreation when the database is disposable.

The operator provisions one `moleculeflow.worker_slots` row per assigned
physical slot with a stable worker UUID, pool, runtime SHA-256, CPU and memory
ceilings, and the SHA-256 bytes of an independently generated worker bearer
credential. Store the raw credential in the supervisor secret store. Provision
allowed model versions in `moleculeflow.worker_models` and eligible tenant/pool
pairs in `moleculeflow.worker_pool_tenants`. Configure
`tenants.max_active_slots` as needed. Its default is one and zero disables new
claims for that tenant. The API uses the lower of the registered resource
report and the operator ceiling for placement.

Generate a random boot UUID on each new supervisor boot. A response-loss retry
uses that same boot UUID and profile. A claim retry uses the same session,
epoch, slot, request UUID and `max_jobs`. A new poll generates a new request UUID.
The worker API retains receipts, including empty receipts, for the lifetime of
the T201 database. The database-wide `claim_receipt_budget` starts at 100,000
receipts and the owner can set `max_receipts` up to 1,000,000 based on available
storage. At capacity, fresh requests receive `503 CAPACITY_UNAVAILABLE` with
`Retry-After`. Existing receipts remain replayable. Monitor `used` and
`max_receipts` as the operator and retain both the counter and receipts in
backups. Resetting the counter or deleting receipts requires an approved
retention design that preserves request-ID rejection.

Resetting a supervisor or letting its lease expire preserves the physical
reservation. Resolve a stranded slot with verified operator isolation under
the [worker protocol](../../contracts/worker-protocol.md).

For an application rollback across 004, stop traffic and use the matching 003
database and artifact snapshot. Fence pre-restore workers and reconcile
acknowledgments and reservations created after the snapshot before reopening.

## M1 acceptance workflow

Run the [M1 quickstart](../../specs/002-job-lifecycle/quickstart.md) in a
fresh disposable Compose project and use a native Linux filesystem. See the
[M1 acceptance assessment](m1-acceptance.md) for the verified 000–003 ledger,
regression results and sampled service memory. The bounded M1 deployment uses
one loopback API, one PostgreSQL service and one Linux-local artifact root.
Keep the same cursor key and durable storage across restarts.

For M1, inspect active-job and artifact quota separately. Queued cancellation
releases an active-job slot after commit while retaining verified input bytes
and their storage charge. Run the bounded reconciler with its dedicated
credential to reclaim eligible unfinished uploads. Restore a compatible
database snapshot and the matching artifact root together, then reconcile
acknowledgments since the snapshot before reopening admission.

## Future execution operator response

Queue age increases: check eligible pool capacity, blocked devices, reaper age and database wait. Rate-limit admission before adding workers if the DB is saturated. Orphan volume grows: inspect upload failures and tombstone/delete backlog. Lease expires: inspect runtime and heartbeat path, confirm supervisor exit and leave the physical slot quarantined until verified. Restore: stop admission and workers, restore DB and exact referenced artifact versions, verify checksums and result/attempt consistency, fence pre-restore worker sessions, then reopen traffic. Test readiness before resuming jobs.
