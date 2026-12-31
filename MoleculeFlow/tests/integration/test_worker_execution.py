"""TEST-M2-02: deterministic mock execution and guarded lease renewal."""

from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from moleculeflow.adapters.mock import mock_output
from moleculeflow.api import create_app
from moleculeflow.worker.supervisor import Supervisor
from tests.integration.test_submission import check_schema, error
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


def renew_body(
    identity: dict[str, Any], grant: dict[str, Any], **changes: Any
) -> dict[str, Any]:
    return {
        "worker_session_id": identity["worker_session_id"],
        "worker_epoch": identity["worker_epoch"],
        "fence": grant["fence"],
        "phase": "EXECUTING",
    } | changes


def renew(
    client: Any, worker: Worker, grant: dict[str, Any], body: dict[str, Any]
) -> Any:
    return client.post(
        f"/internal/v1/attempts/{grant['attempt_id']}/renew",
        headers=worker.auth,
        json=body,
    )


def claimed(
    scenario: Scenario, client: Any
) -> tuple[Worker, dict[str, Any], dict[str, Any]]:
    worker = scenario.workers[0]
    identity = session(worker.register(client))
    enqueue(client, scenario, max_runtime_seconds=120)
    (grant,) = grants(claim(client, worker, claim_body(identity)))
    return worker, identity, grant


def events(scenario: Scenario, job_id: str) -> list[tuple[Any, ...]]:
    return scenario.read(
        "SELECT event_seq, type, metadata FROM moleculeflow.events "
        "WHERE job_id=%s ORDER BY event_seq",
        job_id,
    )


def test_t202_renewal_extends_lease_with_ordered_event(scenario: Scenario) -> None:
    with TestClient(create_app(scenario.settings)) as client:
        worker, identity, grant = claimed(scenario, client)
        # Shorten lease so extension is observable, deadline stays ahead.
        with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
            db.execute(
                "UPDATE moleculeflow.attempts SET lease_expires_at="
                "clock_timestamp()+interval '5 seconds' WHERE id=%s",
                (grant["attempt_id"],),
            )
        first = renew(client, worker, grant, renew_body(identity, grant))
        assert first.status_code == 200, first.text
        check_schema("LeaseReply", first.json())
        second = renew(client, worker, grant, renew_body(identity, grant))
        assert second.status_code == 200, second.text
        assert second.json()["lease_expires_at"] >= first.json()["lease_expires_at"]
    rows = events(scenario, grant["job_id"])
    assert [row[1] for row in rows] == [
        "JOB_ACCEPTED",
        "ATTEMPT_CLAIMED",
        "LEASE_RENEWED",
        "LEASE_RENEWED",
    ]
    assert [row[0] for row in rows] == [1, 2, 3, 4]
    # Duplicate renewals are distinct events (no idempotency key).
    assert rows[2][2]["reported_phase"] == "EXECUTING"
    assert rows[2][2]["lease_expires_at"] == first.json()["lease_expires_at"]


def test_t202_stale_and_expired_renewals_rejected_without_event(
    scenario: Scenario,
) -> None:
    with TestClient(create_app(scenario.settings)) as client:
        worker, identity, grant = claimed(scenario, client)
        wrong_fence = renew(
            client, worker, grant, renew_body(identity, grant, fence="999")
        )
        error(wrong_fence, 409, "STALE_LEASE")
        other = scenario.workers[1]
        error(renew(client, other, grant, renew_body(identity, grant)), 404)
        with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
            db.execute(
                "UPDATE moleculeflow.attempts SET lease_expires_at="
                "started_at+interval '1 millisecond' WHERE id=%s",
                (grant["attempt_id"],),
            )
        error(
            renew(client, worker, grant, renew_body(identity, grant)),
            409,
            "STALE_LEASE",
        )
    assert [row[1] for row in events(scenario, grant["job_id"])] == [
        "JOB_ACCEPTED",
        "ATTEMPT_CLAIMED",
    ]


def test_t202_renewal_rolls_back_when_event_fails(scenario: Scenario) -> None:
    with TestClient(create_app(scenario.settings)) as client:
        worker, identity, grant = claimed(scenario, client)
        with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
            db.execute(
                "UPDATE moleculeflow.attempts SET lease_expires_at="
                "clock_timestamp()+interval '5 seconds' WHERE id=%s",
                (grant["attempt_id"],),
            )
            before = db.execute(
                "SELECT lease_expires_at FROM moleculeflow.attempts WHERE id=%s",
                (grant["attempt_id"],),
            ).fetchone()
            db.execute("""
                CREATE FUNCTION moleculeflow.reject_test_renew_event()
                RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
                BEGIN
                    IF NEW.type = 'LEASE_RENEWED' THEN
                        RAISE EXCEPTION 'injected renewal audit failure';
                    END IF;
                    RETURN NEW;
                END; $$;
                CREATE TRIGGER reject_test_renew_event BEFORE INSERT
                ON moleculeflow.events FOR EACH ROW
                EXECUTE FUNCTION moleculeflow.reject_test_renew_event();
            """)
        try:
            response = renew(client, worker, grant, renew_body(identity, grant))
            assert response.status_code == 503, response.text
        finally:
            with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
                db.execute(
                    "DROP TRIGGER reject_test_renew_event ON moleculeflow.events; "
                    "DROP FUNCTION moleculeflow.reject_test_renew_event();"
                )
                after = db.execute(
                    "SELECT lease_expires_at FROM moleculeflow.attempts WHERE id=%s",
                    (grant["attempt_id"],),
                ).fetchone()
    assert before == after
    assert "LEASE_RENEWED" not in [row[1] for row in events(scenario, grant["job_id"])]


def test_t202_two_workers_reproduce_identical_bytes(scenario: Scenario) -> None:
    outputs = []
    manifests = []
    with TestClient(create_app(scenario.settings)) as client:
        for index, worker in enumerate(scenario.workers):
            identity = session(worker.register(client))
            enqueue(
                client,
                scenario,
                key=f"job-{index}",
                max_runtime_seconds=120,
            )
            body = claim_body(identity)

            def claim_once(
                body: dict[str, Any] = body, worker: Worker = worker
            ) -> dict[str, Any]:
                response = claim(client, worker, body)
                assert response.status_code == 200, response.text
                value: dict[str, Any] = response.json()
                return value

            def renew_once(
                grant: dict[str, Any],
                worker: Worker = worker,
                identity: dict[str, Any] = identity,
            ) -> dict[str, Any]:
                response = renew(client, worker, grant, renew_body(identity, grant))
                assert response.status_code == 200, response.text
                value: dict[str, Any] = response.json()
                return value

            supervisor = Supervisor(
                claim=claim_once, renew=renew_once, renew_interval=0.01
            )
            result = supervisor.run_once()
            assert result is not None and result.cleanup_confirmed
            outputs.append(result.output)
            manifests.append(result.manifest_sha256)
            # Free the slot/tenant capacity for the second worker by
            # ending the attempt directly (T203 owns publication).
            with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
                db.execute(
                    "UPDATE moleculeflow.attempts SET ended_at=clock_timestamp() "
                    "WHERE id=%s",
                    (result.attempt_id,),
                )
                db.execute(
                    "UPDATE moleculeflow.worker_slots SET slot_state='IDLE', "
                    "occupant_attempt_id=NULL WHERE occupant_attempt_id=%s",
                    (result.attempt_id,),
                )
                db.execute(
                    "UPDATE moleculeflow.jobs SET state='FAILED', "
                    "terminal_at=clock_timestamp(), current_attempt_id=NULL "
                    "WHERE id=%s",
                    (result.job_id,),
                )
    assert outputs[0] == outputs[1]
    digests = [item["sha256"] for item in grants_manifest_inputs(scenario)]
    assert outputs[0] == mock_output(digests, {})
    assert manifests[0] != manifests[1]  # manifests identify both runs


def grants_manifest_inputs(scenario: Scenario) -> list[dict[str, Any]]:
    rows = scenario.read(
        "SELECT manifest_bytes FROM moleculeflow.attempts ORDER BY started_at LIMIT 1"
    )
    import json

    manifest = json.loads(bytes(rows[0][0]))
    return list(manifest["input_artifacts"])


def test_t202_renew_unknown_attempt_404(scenario: Scenario) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        grant = {"attempt_id": str(uuid4()), "fence": "1"}
        error(renew(client, worker, grant, renew_body(identity, grant)), 404)
