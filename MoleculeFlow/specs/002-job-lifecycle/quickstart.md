# Validation quickstart for the durable job lifecycle

Run from `MoleculeFlow/` on native Linux or Ubuntu WSL2. Use a disposable
PostgreSQL 17.12 Compose project and Linux-local artifact directory. Install
the locked [CPU-only toolchain](../../docs/operations/development.md#t001-cpu-only-bootstrap).
Run the M1 tests and the full accepted baseline with fresh databases.

```bash
bash scripts/verify_postgres.sh -m m1
bash scripts/verify_postgres.sh
```

If the unfiltered run reaches the local harness deadline, these disjoint
selections cover the same baseline within the existing per-run deadline.
Each invocation starts a fresh Compose project.

```bash
bash scripts/verify_postgres.sh -m 'not m1'
bash scripts/verify_postgres.sh -m m1 -k t103
bash scripts/verify_postgres.sh -m m1 -k 'not t103'
```

To run just the existing live restart regression, use
`bash scripts/verify_postgres.sh -k t103_live_quickstart_cancel_and_restart`.
The [M1 assessment](../../docs/operations/m1-acceptance.md) records the
consolidated HTTP observations and links the independent failure evidence.

### TEST-M1-01 — Submit a durable job

Same-key submission replays identify the same job after response loss and
restart. Changed normalized requests return 409. Independent PostgreSQL
sessions demonstrate that concurrent submissions stay within quota.

### TEST-M1-02 — Upload and retrieve tenant inputs

Bound actual streamed bytes independently of Content-Length. Verify SHA-256
and read back the original bytes. Malformed, oversized or unauthorized inputs
are rejected. Retain the streamed-boundary, ownership and corrupt-read tests.

### TEST-M1-03 — Query and cancel work

Resolve the submission Location, traverse stable tenant-scoped pages and
verify generic 404s for cross-tenant identifiers. Repeated queued cancellation
returns the same job with one cancellation event. Retain concurrency,
rollback and cursor validation results.

## Live HTTP scenario

1. Use the [Compose and database setup](../../docs/operations/development.md#t003-postgresql-foundation)
   with a unique Compose project, a fresh volume and a free loopback port.
   Provision the owner, readiness, submission, artifact and reconciler
   roles with independent passwords. Apply migrations 000–003 with the owner
   DSN. Start Uvicorn with the isolated submission and artifact DSNs, private
   Linux-local root, dedicated cursor key and private tenant token mapping
   described in the [operator setup](../../docs/operations/development.md#t103-job-query-and-cancellation).
   Keep the owner and reconciler credentials outside the API. Disable access
   logs for this run and keep shell tracing disabled.
2. Seed two active tenants with `max_outstanding_jobs = 2` and the enabled
   mock configuration in the
   [`seeded` fixture](../../tests/integration/test_submission.py).
   Use a fresh bearer token for each tenant and the same cursor key after
   restart. For the accounting check, set the API's `MAX_INPUT_BYTES` and
   `TENANT_ARTIFACT_BYTES` overrides to 1024 under the
   `MOLECULEFLOW_` prefix before the first upload.
3. Verify Compose health, then HTTP 200 for `/healthz` and `/readyz`. With the
   first tenant token, request `GET /v1/models` and use the enabled model
   version UUID. Upload the opaque synthetic bytes from
   `printf 'moleculeflow-fixture-v1'` to `POST /v1/artifacts` using
   `Content-Type: application/octet-stream`,
   `X-Artifact-Media-Type: application/octet-stream`, the independently
   computed `X-Content-SHA256` and a fresh `Idempotency-Key`.
   Expect 201. Fetch `/v1/artifacts/{artifact_id}/content` and compare the
   returned bytes and checksum header to the local fixture.
4. Copy the model UUID and uploaded artifact ID and digest into a local copy
   of [job-submit.json](../../contracts/examples/job-submit.json). Post it to
   `/v1/jobs` with a fresh submission key. Expect 201 and Location. Replay
   the same body and key for 200 with the same job ID. Resolve Location and
   validate the response against the [Job schema](../../contracts/schemas/job.schema.json).
5. Submit a second job with a distinct key. Save the cursor from
   `GET /v1/jobs?limit=1` and confirm the second job appears first. A third new
   key returns 429 while both jobs are active. Save the migration ledger,
   including its checksums and applied timestamps.
6. Restart PostgreSQL with its named volume intact and restart Uvicorn with
   the same artifact root, tenant mapping and cursor key. Confirm readiness
   and resolve Location again. Compare the queued job and manifest digest
   with the originals, retrieve and hash the input again, and resume the
   cursor with the same tenant and filter. The next page contains the first
   job. The other tenant's list is empty. Changed content under the original
   submission key returns 409. The other tenant receives the same generic
   404 for each job or artifact as for an unknown UUID of that kind.
7. POST `{"reason":"integration fixture cleanup"}` twice to
   `{Location}/cancel`. Expect two HTTP 200 responses with the same
   CANCELLED job. Replay the original submission for HTTP 200 and the
   cancelled job ID. Retry the third job key for 201. The original verified
   input remains readable. A new upload key returns 429 with the 1024-byte
   quota because the first input remains charged against the next 1024-byte
   reservation.
8. Using the private owner connection, verify one `JOB_ACCEPTED` and one
   `JOB_CANCELLED` event in sequence for the first job, its original verified
   input reference, and that SHA-256 of the persisted canonical manifest
   bytes equals the Job digest. Sum unreclaimed and unabandoned artifact
   charges as defined in [ADR 0003](../../docs/adr/0003-input-artifacts.md).
   Expect one verified 23-byte input with that exact charge. Compare the
   ledger after restart and after an idempotent migration rerun. Record
   status codes, timings and assertion results without logging credentials,
   cursor values or request payloads.

See the [OpenAPI contract](../../contracts/openapi.yaml) for request headers,
response schemas and error envelopes.
