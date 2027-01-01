from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from moleculeflow.api import create_app
from tests.integration.test_submission import TENANT, error
from tests.integration.test_submission import database as database
from tests.integration.test_submission import seeded as seeded
from tests.integration.test_worker_claims import (
    Scenario,
    claim,
    claim_body,
    enqueue,
    grants,
    session,
)
from tests.integration.test_worker_claims import scenario as scenario

pytestmark = pytest.mark.m2


def sweep(scenario: Scenario, retention: str = "7 days") -> dict[str, Any]:
    dsn = scenario.seeded.reconciler_dsn.get_secret_value()
    with psycopg.connect(dsn, autocommit=True) as db:
        row = db.execute(
            "SELECT moleculeflow.sweep_retention(%s::interval, 500)",
            (retention,),
        ).fetchone()
    assert row is not None
    result: dict[str, Any] = row[0]
    return result


def admin(scenario: Scenario, statement: str, *params: Any) -> None:
    with psycopg.connect(scenario.seeded.admin, autocommit=True) as db:
        db.execute(statement, params)


def make_terminal(scenario: Scenario, age: str = "8 days") -> None:
    admin(
        scenario,
        "UPDATE moleculeflow.attempts SET started_at = clock_timestamp()"
        f" - interval '{age}' - interval '60 seconds',"
        f" lease_expires_at = clock_timestamp() - interval '{age}',"
        f" attempt_deadline_at = clock_timestamp() - interval '{age}',"
        f" ended_at = clock_timestamp() - interval '{age}'",
    )
    admin(
        scenario,
        "UPDATE moleculeflow.jobs SET state = 'SUCCEEDED',"
        f" terminal_at = clock_timestamp() - interval '{age}'",
    )
    admin(
        scenario,
        "UPDATE moleculeflow.worker_slots"
        " SET slot_state = 'IDLE', occupant_attempt_id = NULL",
    )
    admin(
        scenario,
        "UPDATE moleculeflow.claim_receipts"
        f" SET recorded_at = clock_timestamp() - interval '{age}'",
    )


def claimed(scenario: Scenario) -> tuple[Any, dict[str, Any]]:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        enqueue(client, scenario)
        body = claim_body(identity)
        assert len(grants(claim(client, worker, body))) == 1
    return worker, body


def test_retention_active_grant_protected(scenario: Scenario) -> None:
    claimed(scenario)
    admin(
        scenario,
        "UPDATE moleculeflow.claim_receipts"
        " SET recorded_at = clock_timestamp() - interval '30 days'",
    )
    result = sweep(scenario)
    assert result["receipts_swept"] == 0
    assert scenario.counts()[1] == 1


def test_retention_tombstone_replay_terminal_and_idempotent(
    scenario: Scenario,
) -> None:
    worker, body = claimed(scenario)
    make_terminal(scenario)
    result = sweep(scenario)
    assert result["receipts_swept"] == 1
    assert scenario.read(
        "SELECT disposition FROM moleculeflow.claim_receipt_tombstones"
    ) == [("TERMINAL",)]
    assert scenario.read("SELECT used FROM moleculeflow.claim_receipt_budget") == [(0,)]
    with TestClient(create_app(scenario.settings)) as client:
        replay = grants(claim(client, worker, body))
    assert len(replay) == 1
    assert replay[0]["disposition"] == "TERMINAL"
    assert scenario.counts()[0] == 1
    again = sweep(scenario)
    assert again["receipts_swept"] == 0
    assert again["tombstones_swept"] == 0


def test_retention_24h_floor_enforced_in_database(scenario: Scenario) -> None:
    worker, body = claimed(scenario)
    make_terminal(scenario, age="12 hours")
    result = sweep(scenario, retention="1 hour")
    assert result["retention_seconds"] == 86400
    assert result["receipts_swept"] == 0
    make_terminal(scenario, age="25 hours")
    result = sweep(scenario, retention="1 hour")
    assert result["receipts_swept"] == 1
    with TestClient(create_app(scenario.settings)) as client:
        replay = grants(claim(client, worker, body))
    assert replay[0]["disposition"] == "TERMINAL"


def test_retention_empty_receipt_tombstone_never_assigns_new_work(
    scenario: Scenario,
) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        body = claim_body(identity)
        assert grants(claim(client, worker, body)) == []
        admin(
            scenario,
            "UPDATE moleculeflow.claim_receipts"
            " SET recorded_at = clock_timestamp() - interval '8 days'",
        )
        assert sweep(scenario)["receipts_swept"] == 1
        enqueue(client, scenario)
        assert grants(claim(client, worker, body)) == []
    assert scenario.counts()[0] == 0


def test_retention_tombstone_expiry_then_session_sweep(
    scenario: Scenario,
) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        first = session(worker.register(client))
        second = session(worker.register(client, boot_id=str(uuid4())))
    assert first["worker_session_id"] != second["worker_session_id"]
    admin(
        scenario,
        "UPDATE moleculeflow.worker_sessions"
        " SET registered_at = clock_timestamp() - interval '8 days'"
        " WHERE session_id = %s",
        first["worker_session_id"],
    )
    result = sweep(scenario)
    assert result["sessions_swept"] == 1
    remaining = scenario.read(
        "SELECT session_id::text FROM moleculeflow.worker_sessions"
    )
    assert remaining == [(second["worker_session_id"],)]


def test_retention_session_with_attempt_provenance_kept(
    scenario: Scenario,
) -> None:
    claimed(scenario)
    make_terminal(scenario)
    admin(
        scenario,
        "UPDATE moleculeflow.worker_sessions"
        " SET registered_at = clock_timestamp() - interval '30 days'",
    )
    # Replace the boot so the attempt session is no longer current.
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        session(worker.register(client, boot_id=str(uuid4())))
    sweep(scenario)
    assert scenario.read("SELECT count(*) FROM moleculeflow.worker_sessions") == [(2,)]


def test_retention_claim_vs_sweep_race(scenario: Scenario) -> None:
    worker, body = claimed(scenario)
    make_terminal(scenario)
    barrier = Barrier(2)

    def replay() -> list[dict[str, Any]]:
        barrier.wait(timeout=10)
        with TestClient(create_app(scenario.settings)) as client:
            return grants(claim(client, worker, body))

    def run_sweep() -> dict[str, Any]:
        barrier.wait(timeout=10)
        return sweep(scenario)

    with ThreadPoolExecutor(max_workers=2) as threads:
        replay_future = threads.submit(replay)
        sweep_future = threads.submit(run_sweep)
        replayed = replay_future.result(timeout=30)
        sweep_future.result(timeout=30)
    assert len(replayed) == 1
    assert replayed[0]["disposition"] == "TERMINAL"
    assert scenario.counts()[0] == 1
    assert scenario.read(
        "SELECT count(*) FROM moleculeflow.claim_receipt_tombstones"
    ) == [(1,)]


def test_retention_tombstone_replay_tenant_disabled_forbidden(
    scenario: Scenario,
) -> None:
    worker, body = claimed(scenario)
    make_terminal(scenario)
    assert sweep(scenario)["receipts_swept"] == 1
    admin(
        scenario,
        "UPDATE moleculeflow.tenants SET active = false WHERE id = %s",
        TENANT,
    )
    with TestClient(create_app(scenario.settings)) as client:
        error(claim(client, worker, body), 403, "FORBIDDEN")
    assert scenario.counts()[0] == 1


def test_retention_tombstone_replay_pool_mapping_removed_forbidden(
    scenario: Scenario,
) -> None:
    worker, body = claimed(scenario)
    make_terminal(scenario)
    assert sweep(scenario)["receipts_swept"] == 1
    admin(
        scenario,
        "DELETE FROM moleculeflow.worker_pool_tenants WHERE tenant_id = %s",
        TENANT,
    )
    with TestClient(create_app(scenario.settings)) as client:
        error(claim(client, worker, body), 403, "FORBIDDEN")
    assert scenario.counts()[0] == 1
