"""TEST-M2-03: verified result publication."""

import threading
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import rfc8785
from fastapi.testclient import TestClient

from moleculeflow.api import create_app
from tests.integration.test_submission import (
    INPUT,
    OTHER_TOKEN,
    TENANT,
    TOKEN,
    check_schema,
    error,
)
from tests.integration.test_submission import database as database
from tests.integration.test_submission import seeded as seeded
from tests.integration.test_worker_claims import (
    Scenario,
    Worker,
    claim,
    claim_body,
    enqueue,
    grants,
    session,
)
from tests.integration.test_worker_claims import scenario as scenario

pytestmark = pytest.mark.m2
OUTPUT = b'{"prediction":1}'


def claimed(
    scenario: Scenario, client: Any
) -> tuple[Worker, dict[str, Any], dict[str, Any]]:
    worker = scenario.workers[0]
    identity = session(worker.register(client))
    enqueue(client, scenario, max_runtime_seconds=120)
    (grant,) = grants(claim(client, worker, claim_body(identity)))
    return worker, identity, grant


def candidate(
    scenario: Scenario,
    grant: dict[str, Any],
    *,
    attempt_id: str | None = None,
    tenant: Any = TENANT,
    digest: str | None = None,
) -> str:
    artifact_id = str(uuid4())
    with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
        db.execute(
            "INSERT INTO moleculeflow.artifacts "
            "(id, tenant_id, purpose, sha256, size_bytes, media_type, "
            "storage_key, attempt_id, state, verified_at) VALUES "
            "(%s,%s,'CANDIDATE',%s,%s,'application/json',%s,%s,'VERIFIED',"
            "clock_timestamp())",
            (
                artifact_id,
                tenant,
                digest or sha256(OUTPUT).hexdigest(),
                len(OUTPUT),
                uuid4().hex,
                attempt_id or grant["attempt_id"],
            ),
        )
    return artifact_id


def manifest(grant: dict[str, Any], artifact_id: str, **changes: Any) -> dict[str, Any]:
    execution = grant["manifest"]
    value: dict[str, Any] = {
        "job_id": grant["job_id"],
        "attempt_id": grant["attempt_id"],
        "execution_manifest_sha256": grant["manifest_sha256"],
        "outputs": [
            {
                "name": "prediction.json",
                "artifact_id": artifact_id,
                "sha256": sha256(OUTPUT).hexdigest(),
                "media_type": "application/json",
            }
        ],
        "validation": {
            "validator_version": "mock-v1",
            "passed": True,
            "summary": "Output digest and JSON structure match.",
        },
        "provenance": {
            "runtime_sha256": execution["runtime_sha256"],
            "model_sha256": execution["model_sha256"],
            "source_revision": "test-revision",
            "device_description": "CPU fixture",
            "framework_version": "python3.12",
            "driver_version": "not-applicable",
            "precision": "integer-and-bytes",
            "deterministic_requested": True,
            "determinism_limitations": [],
            "dependency_digests": {},
        },
    }
    return value | changes


def commit_body(
    identity: dict[str, Any],
    grant: dict[str, Any],
    value: dict[str, Any],
    **changes: Any,
) -> dict[str, Any]:
    return {
        "worker_session_id": identity["worker_session_id"],
        "worker_epoch": identity["worker_epoch"],
        "fence": grant["fence"],
        "manifest_sha256": sha256(rfc8785.dumps(value)).hexdigest(),
        "manifest": value,
    } | changes


def commit(
    client: Any, worker: Worker, grant: dict[str, Any], body: dict[str, Any]
) -> Any:
    return client.post(
        f"/internal/v1/attempts/{grant['attempt_id']}/commit",
        headers=worker.auth,
        json=body,
    )


def test_t203_publish_replay_after_lease_expiry_one_result(
    scenario: Scenario,
) -> None:
    with TestClient(create_app(scenario.settings)) as client:
        worker, identity, grant = claimed(scenario, client)
        artifact_id = candidate(scenario, grant)
        body = commit_body(identity, grant, manifest(grant, artifact_id))
        first = commit(client, worker, grant, body)
        assert first.status_code == 200, first.text
        check_schema("PublishedResult", first.json())
        # Lost response + lease expiry: exact replay returns the original.
        with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
            db.execute(
                "UPDATE moleculeflow.attempts SET lease_expires_at="
                "started_at+interval '1 millisecond' WHERE id=%s",
                (grant["attempt_id"],),
            )
        replay = commit(client, worker, grant, body)
        assert replay.status_code == 200, replay.text
        assert replay.json() == first.json()
        changed = commit_body(
            identity,
            grant,
            manifest(
                grant,
                artifact_id,
                validation={
                    "validator_version": "mock-v1",
                    "passed": True,
                    "summary": "changed",
                },
            ),
        )
        error(commit(client, worker, grant, changed), 409, "IDEMPOTENCY_CONFLICT")
        read = client.get(
            f"/v1/jobs/{grant['job_id']}/result",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        assert read.status_code == 200, read.text
        assert read.json() == first.json()
        cleanup = {
            "worker_session_id": identity["worker_session_id"],
            "worker_epoch": identity["worker_epoch"],
            "slot_id": grant["slot_id"],
            "occupant_generation": grant["occupant_generation"],
            "attempt_ids": [grant["attempt_id"]],
            "process_exit_verified": True,
            "device_cleanup_verified": True,
        }
        done = client.post(
            "/internal/v1/slots/cleanup", headers=worker.auth, json=cleanup
        )
        assert done.status_code == 200, done.text
        check_schema("CleanupReply", done.json())
        assert done.json()["slot_state"] == "IDLE"
        again = client.post(
            "/internal/v1/slots/cleanup", headers=worker.auth, json=cleanup
        )
        assert again.status_code == 200, again.text
    rows = scenario.read(
        "SELECT (SELECT count(*) FROM moleculeflow.results), "
        "(SELECT state FROM moleculeflow.jobs WHERE id=%s), "
        "(SELECT purpose FROM moleculeflow.artifacts WHERE id=%s), "
        "(SELECT attestation_scope FROM moleculeflow.cleanup_attestations), "
        "(SELECT metadata->>'cleanup_attestation_scope' FROM moleculeflow.events "
        "WHERE job_id=%s AND type='RESULT_COMMITTED')",
        grant["job_id"],
        artifact_id,
        grant["job_id"],
    )
    assert rows == [(1, "SUCCEEDED", "PUBLISHED", "process_group", "process_group")]


def test_t203_rejects_stale_owner_and_digest(scenario: Scenario) -> None:
    with TestClient(create_app(scenario.settings)) as client:
        worker, identity, grant = claimed(scenario, client)
        artifact_id = candidate(scenario, grant)
        value = manifest(grant, artifact_id)
        error(
            commit(
                client, worker, grant, commit_body(identity, grant, value, fence="999")
            ),
            409,
            "STALE_LEASE",
        )
        bad_digest = commit_body(identity, grant, value, manifest_sha256="0" * 64)
        error(commit(client, worker, grant, bad_digest), 422, "INTEGRITY_FAILURE")
        wrong_owner = candidate(scenario, grant, attempt_id=str(uuid4()))
        error(
            commit(
                client,
                worker,
                grant,
                commit_body(identity, grant, manifest(grant, wrong_owner)),
            ),
            422,
            "INTEGRITY_FAILURE",
        )
        wrong_sha = candidate(scenario, grant, digest="1" * 64)
        error(
            commit(
                client,
                worker,
                grant,
                commit_body(identity, grant, manifest(grant, wrong_sha)),
            ),
            422,
            "INTEGRITY_FAILURE",
        )
        other = scenario.workers[1]
        error(commit(client, other, grant, commit_body(identity, grant, value)), 404)
    assert scenario.read("SELECT count(*) FROM moleculeflow.results") == [(0,)]
    assert scenario.read(
        "SELECT state FROM moleculeflow.jobs WHERE id=%s", grant["job_id"]
    ) == [("RUNNING",)]


def _wait_for_blocked_commit(scenario: Scenario) -> None:
    # Deterministic condition, not a sleep assumption: an ungranted lock
    # held by the commit transaction must appear in pg_locks.
    with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
        for _ in range(500):
            row = db.execute(
                "SELECT count(*) FROM pg_locks WHERE NOT granted"
            ).fetchone()
            if row is not None and row[0] > 0:
                return
            threading.Event().wait(0.01)
    raise AssertionError("commit never blocked on the held job lock")


@pytest.mark.parametrize("cancel_first", [True, False])
def test_t203_forced_commit_cancel_orderings(
    scenario: Scenario, cancel_first: bool
) -> None:
    with TestClient(create_app(scenario.settings)) as client:
        worker, identity, grant = claimed(scenario, client)
        artifact_id = candidate(scenario, grant)
        body = commit_body(identity, grant, manifest(grant, artifact_id))
        with psycopg.connect(scenario.seeded.admin) as holder:
            holder.execute(
                "SELECT id FROM moleculeflow.jobs WHERE id=%s FOR UPDATE",
                (grant["job_id"],),
            )
            if cancel_first:
                holder.execute(
                    "UPDATE moleculeflow.jobs SET state='CANCELLED', "
                    "terminal_at=clock_timestamp(), fence=fence+1 WHERE id=%s",
                    (grant["job_id"],),
                )
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(commit, client, worker, grant, body)
                _wait_for_blocked_commit(scenario)
                holder.commit()
                response = future.result(timeout=10)
        if cancel_first:
            error(response, 409, "STALE_LEASE")
            assert scenario.read("SELECT count(*) FROM moleculeflow.results") == [(0,)]
            assert scenario.read(
                "SELECT state FROM moleculeflow.jobs WHERE id=%s", grant["job_id"]
            ) == [("CANCELLED",)]
        else:
            assert response.status_code == 200, response.text
            cancel = client.post(
                f"/v1/jobs/{grant['job_id']}/cancel",
                headers={"Authorization": f"Bearer {TOKEN}"},
                json={"reason": "too late"},
            )
            assert cancel.status_code == 409, cancel.text
            assert scenario.read(
                "SELECT state FROM moleculeflow.jobs WHERE id=%s", grant["job_id"]
            ) == [("SUCCEEDED",)]


def test_t203_tenant_downloads_published_output_only(scenario: Scenario) -> None:
    with TestClient(create_app(scenario.settings)) as client:
        worker, identity, grant = claimed(scenario, client)
        artifact_id = candidate(scenario, grant)
        unpublished = candidate(scenario, grant)
        for aid in (artifact_id, unpublished):
            (key,) = scenario.read(
                "SELECT storage_key FROM moleculeflow.artifacts WHERE id=%s", aid
            )[0]
            path = scenario.seeded.root / key
            path.write_bytes(OUTPUT)
            path.chmod(0o400)
        own = {"Authorization": f"Bearer {TOKEN}"}
        other = {"Authorization": f"Bearer {OTHER_TOKEN}"}
        # Unpublished candidate is never tenant-visible.
        error(client.get(f"/v1/artifacts/{unpublished}/content", headers=own), 404)
        body = commit_body(identity, grant, manifest(grant, artifact_id))
        assert commit(client, worker, grant, body).status_code == 200
        fetched = client.get(f"/v1/artifacts/{artifact_id}/content", headers=own)
        assert fetched.status_code == 200, fetched.text
        assert fetched.content == OUTPUT
        assert fetched.headers["X-Content-SHA256"] == sha256(OUTPUT).hexdigest()
        error(client.get(f"/v1/artifacts/{artifact_id}/content", headers=other), 404)
        error(client.get(f"/v1/artifacts/{unpublished}/content", headers=own), 404)
        # Input download still works for the owning tenant.
        fetched_input = client.get(f"/v1/artifacts/{INPUT}/content", headers=own)
        assert fetched_input.status_code == 200, fetched_input.text
