# Validation Quickstart: Durable job lifecycle

Planned after implementation. Start the CPU-only Compose profile with `docker compose -f deploy/compose.yaml up -d`. Apply the feature migration if applicable. Run `uv run pytest -m m1` against a fresh test database. Capture each expected observation below.

### TEST-M1-01 — Submit a durable job

Given a valid model and uploaded input, when I submit twice with the same key and body, then one queued job exists and both responses identify it.

Negative case: Same key with different normalized body fails. Concurrent submits cannot exceed quota.

Evidence: Retain two-session SQL race test, API contract evidence and restart logs.

### TEST-M1-02 — Upload and retrieve tenant inputs

Given malformed, oversized or unauthorized input, when I attempt upload or retrieval, then the API rejects it and no job can reference it.

Negative case: Enforce streamed bytes independently of Content-Length, verify SHA-256 and prevent traversal.

Evidence: Retain chunked oversized request test, ownership tests and corrupt-read evidence.

### TEST-M1-03 — Query and cancel work

Given a queued job, when I cancel twice, then the state stays CANCELLED and there is one cancellation event.

Negative case: Stable pagination and generic not-found for cross-tenant IDs.

Evidence: Retain cancel-vs-submit/read tests and pagination fixture results.

## HTTP scenario to run after M1

The local fixture setup seeds one enabled mock model and issues a tenant-scoped token. Export `MF_API` for the base URL and `MF_TOKEN` for that token. Use a unique key prefix per test run and preserve the same key for replays.

Apply migration 003 and provision the same API cursor key across restarts.
Use the explicit model metadata from the deterministic fixture. See the
[T103 operator setup](../../docs/operations/development.md#t103-job-query-and-cancellation).

```bash
curl --fail-with-body -H "Authorization: Bearer $MF_TOKEN" "$MF_API/v1/models"
printf 'moleculeflow-fixture-v1' > /tmp/moleculeflow-fixture.bin
curl --fail-with-body -i -X POST "$MF_API/v1/artifacts" \
  -H "Authorization: Bearer $MF_TOKEN" \
  -H 'Content-Type: application/octet-stream' \
  -H 'X-Artifact-Media-Type: application/octet-stream' \
  -H "Idempotency-Key: $MF_RUN-input" \
  --data-binary @/tmp/moleculeflow-fixture.bin
```

Copy the returned artifact ID and SHA-256 and the listed mock model version ID into a local copy of [job-submit.json](../../contracts/examples/job-submit.json). Post that file twice with the same key.

```bash
curl --fail-with-body -i -X POST "$MF_API/v1/jobs" \
  -H "Authorization: Bearer $MF_TOKEN" \
  -H 'Content-Type: application/json' \
  -H "Idempotency-Key: $MF_RUN-job" \
  --data-binary @/tmp/moleculeflow-submit.json
```

Expect 201 with a Location header, then 200 with the same job ID. Restart API and PostgreSQL with their volumes intact and read the Location with the same token. Send a modified request with the same key and assert 409. Send two POST requests to the cancel endpoint and verify a single CANCELLED transition. Use a second tenant token to verify the job and artifact reads return 404.

Supply `{"reason":"integration fixture cleanup"}` as the JSON body for both cancellation requests. Compare the persisted cancellation event count using the test database fixture.

Create a second job, request `GET /v1/jobs?limit=1`, and save the cursor in
the test client. After restarting the API and PostgreSQL, resume the walk with
the same filter and credentials. The continuation should still resolve.
Replaying the first submission should identify the same cancelled job and
the uploaded input should remain readable.
