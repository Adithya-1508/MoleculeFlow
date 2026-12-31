import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
from typing import Any, LiteralString
from uuid import uuid4

import httpx
import psycopg
import pytest
import rfc8785
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from pydantic import SecretStr
from starlette.types import Message, Receive, Scope, Send

from moleculeflow import migrations
from moleculeflow.api import create_app
from moleculeflow.settings import Settings
from src.moleculeflow.db import claims
from src.moleculeflow.db.submission import Cursor
from tests.integration.test_submission import (
    MODEL,
    OTHER,
    OTHER_TOKEN,
    RESOURCES,
    TENANT,
    TOKEN,
    Seeded,
    api_process,
    check_schema,
    compose_command,
    compose_port,
    error,
    submit,
)
from tests.integration.test_submission import database as database
from tests.integration.test_submission import seeded as seeded

pytestmark = pytest.mark.m2
REGISTER = "/internal/v1/workers/register"
CLAIM = "/internal/v1/claims"
BIGINT_MAX = 9223372036854775807


@dataclass(frozen=True)
class Worker:
    token: str
    inventory: dict[str, Any]

    @classmethod
    def new(cls) -> "Worker":
        return cls(
            uuid4().hex + uuid4().hex,
            {
                "worker_id": str(uuid4()),
                "slot_id": str(uuid4()),
                "boot_id": str(uuid4()),
                "pool": "trusted-cpu",
                "model_version_ids": [str(MODEL)],
                "runtime_sha256": "c" * 64,
                "reported_resources": RESOURCES,
            },
        )

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def register(self, client: httpx.Client, **changes: Any) -> httpx.Response:
        return client.post(REGISTER, headers=self.auth, json=self.inventory | changes)


@dataclass(frozen=True)
class Scenario:
    seeded: Seeded
    settings: Settings
    workers: tuple[Worker, Worker]

    def read(self, query: str, *params: Any) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.seeded.admin, connect_timeout=3) as db:
            return db.execute(query, params).fetchall()

    def counts(self) -> tuple[Any, ...]:
        return self.read(
            "SELECT (SELECT count(*) FROM moleculeflow.attempts), "
            "(SELECT count(*) FROM moleculeflow.claim_receipts), "
            "(SELECT count(*) FROM moleculeflow.events WHERE type='ATTEMPT_CLAIMED'), "
            "(SELECT count(*) FROM moleculeflow.worker_slots "
            "WHERE occupant_attempt_id IS NOT NULL)"
        )[0]


@pytest.fixture
def scenario(seeded: Seeded) -> Scenario:
    workers = Worker.new(), Worker.new()
    info = conninfo_to_dict(seeded.admin)
    worker_dsn = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_WORKER_DSN"],
        dbname=info["dbname"],
        port=info["port"],
    )
    with psycopg.connect(seeded.admin, connect_timeout=3) as db:
        db.execute(
            "INSERT INTO moleculeflow.worker_pool_tenants VALUES (%s, %s)",
            ("trusted-cpu", TENANT),
        )
        for worker in workers:
            inv = worker.inventory
            db.execute(
                "INSERT INTO moleculeflow.worker_slots "
                "(slot_id, worker_id, pool, credential_sha256, cpu_millicores, "
                "memory_bytes, runtime_sha256) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (
                    inv["slot_id"],
                    inv["worker_id"],
                    inv["pool"],
                    sha256(worker.token.encode()).digest(),
                    RESOURCES["cpu_millicores"],
                    RESOURCES["memory_bytes"],
                    inv["runtime_sha256"],
                ),
            )
            db.execute(
                "INSERT INTO moleculeflow.worker_models VALUES (%s, %s)",
                (inv["worker_id"], MODEL),
            )
    settings = seeded.settings.model_copy(
        update={"worker_database_dsn": SecretStr(worker_dsn)}
    )
    return Scenario(seeded, settings, workers)


def session(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    value: dict[str, Any] = response.json()
    check_schema("WorkerSession", value)
    return value


def claim_body(identity: dict[str, Any]) -> dict[str, Any]:
    return {
        **{
            key: identity[key]
            for key in ("worker_session_id", "worker_epoch", "slot_id")
        },
        "request_id": str(uuid4()),
        "max_jobs": 1,
    }


def claim(client: httpx.Client, worker: Worker, body: dict[str, Any]) -> httpx.Response:
    return client.post(CLAIM, headers=worker.auth, json=body)


def grants(response: httpx.Response) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    check_schema("ClaimResponse", response.json())
    value: list[dict[str, Any]] = response.json()["grants"]
    return value


def enqueue(
    client: httpx.Client,
    scenario: Scenario,
    *,
    key: str = "job",
    tenant_token: str = TOKEN,
    **changes: Any,
) -> str:
    response = submit(client, scenario.seeded, key, tenant_token, **changes)
    assert response.status_code == 201, response.text
    return str(response.json()["job_id"])


def test_t201_worker_routes_require_worker_credential() -> None:
    with TestClient(create_app(Settings())) as client:
        for path in (REGISTER, CLAIM):
            error(client.post(path, json={}), 401, "UNAUTHENTICATED")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE moleculeflow.worker_slots "
        "SET occupant_attempt_id=NULL, slot_state='IDLE'",
        "INSERT INTO moleculeflow.worker_sessions "
        "SELECT * FROM moleculeflow.worker_sessions",
        "INSERT INTO moleculeflow.attempts SELECT * FROM moleculeflow.attempts",
        "INSERT INTO moleculeflow.claim_receipts "
        "SELECT * FROM moleculeflow.claim_receipts",
    ],
)
def test_t201_review_f1_worker_sql_cannot_write_authority(
    scenario: Scenario, statement: str
) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        enqueue(client, scenario)
        assert len(grants(claim(client, worker, claim_body(identity)))) == 1
    dsn = scenario.settings.worker_database_dsn
    assert dsn is not None
    with psycopg.connect(dsn.get_secret_value(), autocommit=True) as db:
        assert db.execute("SELECT current_user").fetchone() == (
            "moleculeflow_worker_api",
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            # Roll back even when the reviewed role incorrectly authorizes the write.
            with db.transaction(force_rollback=True):
                db.execute(sql.SQL(statement))
    assert scenario.counts() == (1, 1, 1, 1)


def test_t201_review_f1_guard_requires_worker_proof_and_rolls_back_event(
    scenario: Scenario,
) -> None:
    worker, other = scenario.workers
    dsn = scenario.settings.worker_database_dsn
    assert dsn is not None
    with TestClient(create_app(scenario.settings)) as client:
        body = claim_body(session(worker.register(client)))
        job = enqueue(client, scenario)

    statement = (
        "SELECT moleculeflow.claim_worker(%s,%s::uuid,%s::bigint,%s::uuid,%s::uuid,%s)"
    )
    proof = tuple(
        body[k] for k in ("worker_session_id", "worker_epoch", "slot_id", "request_id")
    )
    digest = sha256(worker.token.encode()).digest()
    with psycopg.connect(dsn.get_secret_value(), autocommit=True) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT credential_sha256 FROM moleculeflow.worker_slots")
        assert db.execute(statement, (bytes(32), *proof, 1)).fetchone() == (
            "UNAUTHENTICATED",
        )
        assert db.execute(
            statement, (sha256(other.token.encode()).digest(), *proof, 1)
        ).fetchone() == ("FORBIDDEN",)
        with pytest.raises(psycopg.errors.RaiseException, match="read committed"):
            with db.transaction():
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                db.execute(statement, (digest, *proof, 1))

        with psycopg.connect(scenario.seeded.admin) as owner:
            owner.execute("""
                CREATE FUNCTION moleculeflow.reject_test_claim_event() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'injected claim audit failure';
                END;
                $$;
                CREATE TRIGGER reject_test_claim_event
                BEFORE INSERT ON moleculeflow.events
                FOR EACH ROW WHEN (NEW.type = 'ATTEMPT_CLAIMED')
                EXECUTE FUNCTION moleculeflow.reject_test_claim_event()
            """)
        with pytest.raises(
            psycopg.errors.RaiseException, match="injected claim audit failure"
        ):
            db.execute(statement, (digest, *proof, 1))
        assert scenario.counts() == (0, 0, 0, 0)
        assert scenario.read(
            "SELECT state, fence, current_attempt_id "
            "FROM moleculeflow.jobs WHERE id=%s",
            job,
        ) == [("QUEUED", 0, None)]
        with psycopg.connect(scenario.seeded.admin) as owner:
            owner.execute("DROP TRIGGER reject_test_claim_event ON moleculeflow.events")
            owner.execute("DROP FUNCTION moleculeflow.reject_test_claim_event()")
        result = db.execute(statement, (digest, *proof, 1)).fetchone()
        assert result is not None and result[0]["grants"][0]["job_id"] == job
    assert scenario.counts() == (1, 1, 1, 1)
    print("F1 SQL login denied mismatched proof and rolled back audit failure")


def test_t201_review_f2_skips_locked_job_across_tenants(scenario: Scenario) -> None:
    worker = scenario.workers[0]
    with psycopg.connect(scenario.seeded.admin) as db:
        db.execute(
            "INSERT INTO moleculeflow.worker_pool_tenants VALUES (%s,%s)",
            ("trusted-cpu", OTHER),
        )
    other_input = scenario.seeded.artifact(uuid4(), OTHER)
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        older = enqueue(client, scenario)
        younger = enqueue(
            client, scenario, tenant_token=OTHER_TOKEN, inputs=[other_input]
        )
        with psycopg.connect(scenario.seeded.admin) as holder:
            holder.execute(
                "SELECT id FROM moleculeflow.jobs WHERE id=%s FOR UPDATE", (older,)
            )
            result = grants(claim(client, worker, claim_body(identity)))
        assert [item["job_id"] for item in result] == [younger]
    assert scenario.read(
        "SELECT id::text, state FROM moleculeflow.jobs ORDER BY created_at"
    ) == [(older, "QUEUED"), (younger, "RUNNING")]
    assert scenario.read(
        "SELECT a.tenant_id, a.job_id::text FROM moleculeflow.claim_receipts r "
        "JOIN moleculeflow.attempts a ON a.id=r.attempt_id"
    ) == [(OTHER, younger)]
    assert scenario.counts() == (1, 1, 1, 1)
    print("F2 locked oldest tenant A job; tenant B received the sole durable attempt")


def test_t201_review_f3_rechecks_queue_age_after_artifact_lock(
    scenario: Scenario,
) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        body = claim_body(session(worker.register(client)))
        job = enqueue(client, scenario)
        with (
            ThreadPoolExecutor(max_workers=1) as thread,
            psycopg.connect(scenario.seeded.admin) as holder,
            psycopg.connect(scenario.seeded.admin, autocommit=True) as observer,
        ):
            holder.execute(
                "SELECT a.id FROM moleculeflow.artifacts a "
                "JOIN moleculeflow.job_inputs i "
                "ON a.id=i.artifact_id WHERE i.job_id=%s FOR UPDATE OF a",
                (job,),
            )
            observer.execute(
                "UPDATE moleculeflow.jobs "
                "SET created_at=clock_timestamp()-interval '24 hours' "
                "+ interval '3 seconds' WHERE id=%s",
                (job,),
            )
            poll = thread.submit(claim, client, worker, body)
            deadline = monotonic() + 2.5
            while monotonic() < deadline:
                blocked = observer.execute(
                    "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE "
                    "usename='moleculeflow_worker_api' AND datname=current_database() "
                    "AND %s=ANY(pg_blocking_pids(pid)))",
                    (holder.info.backend_pid,),
                ).fetchone()
                if blocked == (True,):
                    break
                sleep(0.02)
            assert blocked == (True,), "worker must be waiting on the artifact"
            observer.execute(
                "SELECT pg_sleep(greatest(0, extract(epoch FROM "
                "created_at+interval '24 hours' "
                "-clock_timestamp()))+0.05) FROM moleculeflow.jobs WHERE id=%s",
                (job,),
            )
            holder.commit()
            assert grants(poll.result(timeout=8)) == []
        assert grants(claim(client, worker, body)) == []
    assert scenario.read(
        "SELECT state, fence, current_attempt_id FROM moleculeflow.jobs WHERE id=%s",
        job,
    ) == [("QUEUED", 0, None)]
    assert scenario.counts() == (0, 1, 0, 0)
    print(
        "F3 observed artifact lock wait, passed the cutoff on DB clock, committed empty"
    )


def test_t201_review_f4_ready_role_has_every_required_select(
    scenario: Scenario,
) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        body = claim_body(session(worker.register(client)))
        enqueue(client, scenario)
        assert client.get("/readyz").status_code == 200
        with psycopg.connect(scenario.seeded.admin) as owner:
            owner.execute(
                "REVOKE SELECT (manifest_bytes) ON moleculeflow.jobs "
                "FROM moleculeflow_worker_api"
            )
        ready = client.get("/readyz")
        if ready.status_code == 200:
            # If the role has no direct dependency, the actual claim must still work.
            assert len(grants(claim(client, worker, body))) == 1
        else:
            error(ready, 503, "STORAGE_UNAVAILABLE")


WORKER_ROLE = "moleculeflow_worker_api"
CLAIM_ROUTINE = "moleculeflow.claim_worker(bytea, uuid, bigint, uuid, uuid, integer)"


@pytest.mark.parametrize(
    ("change", "restore"),
    [
        (
            f"GRANT SELECT (manifest_bytes) ON moleculeflow.jobs TO {WORKER_ROLE}",
            f"REVOKE SELECT (manifest_bytes) ON moleculeflow.jobs FROM {WORKER_ROLE}",
        ),
        (
            f"REVOKE SELECT ON moleculeflow_meta.schema_migrations FROM {WORKER_ROLE}",
            f"GRANT SELECT ON moleculeflow_meta.schema_migrations TO {WORKER_ROLE}",
        ),
        (
            f"GRANT UPDATE (slot_state) ON moleculeflow.worker_slots TO {WORKER_ROLE}",
            f"REVOKE UPDATE (slot_state) ON moleculeflow.worker_slots "
            f"FROM {WORKER_ROLE}",
        ),
        (
            f"REVOKE EXECUTE ON FUNCTION {CLAIM_ROUTINE} FROM {WORKER_ROLE}",
            f"GRANT EXECUTE ON FUNCTION {CLAIM_ROUTINE} TO {WORKER_ROLE}",
        ),
        (
            f"GRANT EXECUTE ON FUNCTION {CLAIM_ROUTINE} TO PUBLIC",
            f"REVOKE EXECUTE ON FUNCTION {CLAIM_ROUTINE} FROM PUBLIC",
        ),
        (
            "ALTER DEFAULT PRIVILEGES IN SCHEMA moleculeflow "
            "GRANT EXECUTE ON FUNCTIONS TO PUBLIC",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA moleculeflow "
            "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC",
        ),
        (
            f"GRANT moleculeflow_readiness TO {WORKER_ROLE}",
            f"REVOKE moleculeflow_readiness FROM {WORKER_ROLE}",
        ),
        (
            f"GRANT {WORKER_ROLE} TO moleculeflow_readiness",
            f"REVOKE {WORKER_ROLE} FROM moleculeflow_readiness",
        ),
        (
            f"ALTER FUNCTION {CLAIM_ROUTINE} SET search_path = pg_catalog, public",
            f"ALTER FUNCTION {CLAIM_ROUTINE} SET search_path = pg_catalog",
        ),
    ],
    ids=[
        "unexpected-column",
        "required-table",
        "forbidden-update",
        "required-execute",
        "public-execute",
        "default-execute",
        "inherits",
        "can-assume",
        "search-path",
    ],
)
def test_t201_review_f4_readiness_rejects_acl_drift(
    scenario: Scenario, change: str, restore: str
) -> None:
    with (
        psycopg.connect(scenario.seeded.admin, autocommit=True) as owner,
        TestClient(create_app(scenario.settings)) as client,
    ):
        assert client.get("/readyz").status_code == 200
        owner.execute(sql.SQL(change))
        try:
            error(client.get("/readyz"), 503, "STORAGE_UNAVAILABLE")
            with pytest.raises(migrations.MigrationError):
                migrations.migrate(owner)
        finally:
            owner.execute(sql.SQL(restore))
        assert client.get("/readyz").status_code == 200
        assert not migrations.migrate(owner)


def test_t201_review_f5_receipt_boundary_preserves_replay(scenario: Scenario) -> None:
    first, second = scenario.workers
    with psycopg.connect(scenario.seeded.admin) as owner:
        if owner.execute(
            "SELECT to_regclass('moleculeflow.claim_receipt_budget')"
        ).fetchone() != (None,):
            owner.execute("UPDATE moleculeflow.claim_receipt_budget SET max_receipts=2")
    with TestClient(create_app(scenario.settings)) as client:
        initial = session(first.register(client))
        other = session(second.register(client))
        original = claim_body(initial)
        assert grants(claim(client, first, original)) == []
        bodies = [claim_body(initial), claim_body(other)]
        barrier = Barrier(2)

        def poll(worker: Worker, body: dict[str, Any]) -> httpx.Response:
            barrier.wait(timeout=5)
            return claim(client, worker, body)

        with ThreadPoolExecutor(max_workers=2) as threads:
            one = threads.submit(poll, first, bodies[0])
            two = threads.submit(poll, second, bodies[1])
            responses = [one.result(timeout=8), two.result(timeout=8)]
        assert sorted(r.status_code for r in responses) == [200, 503]
        for worker, body, reply in zip(
            scenario.workers, bodies, responses, strict=True
        ):
            if reply.status_code == 200:
                assert grants(claim(client, worker, body)) == []
            else:
                error(reply, 503, "CAPACITY_UNAVAILABLE")
        with psycopg.connect(scenario.seeded.admin) as owner:
            owner.execute(
                "UPDATE moleculeflow.claim_receipts "
                "SET recorded_at=now()-interval '25h'"
            )
        assert grants(claim(client, first, original)) == []
        enqueue(client, scenario)
        error(claim(client, first, claim_body(initial)), 503, "CAPACITY_UNAVAILABLE")
        replacement = session(first.register(client, boot_id=str(uuid4())))
        error(
            claim(
                client,
                first,
                claim_body(replacement) | {"request_id": original["request_id"]},
            ),
            409,
            "STALE_LEASE",
        )
        assert grants(claim(client, first, original)) == []
    assert scenario.counts() == (0, 2, 0, 0)
    print("F5 concurrent polls contended for the final receipt and replay survived")


def test_t201_review_f5_replays_grant_at_full_receipt_budget(
    scenario: Scenario,
) -> None:
    worker, other = scenario.workers
    with psycopg.connect(scenario.seeded.admin) as owner:
        owner.execute("UPDATE moleculeflow.claim_receipt_budget SET max_receipts=1")
    with TestClient(create_app(scenario.settings)) as client:
        body = claim_body(session(worker.register(client)))
        other_body = claim_body(session(other.register(client)))
        job = enqueue(client, scenario)
        (original,) = grants(claim(client, worker, body))
        error(claim(client, other, other_body), 503, "CAPACITY_UNAVAILABLE")
        assert grants(claim(client, worker, body)) == [original]
        assert original["job_id"] == job
    assert scenario.counts() == (1, 1, 1, 1)


def test_t201_two_worker_processes_race_for_one_job(scenario: Scenario) -> None:
    with api_process(scenario.settings) as client:
        bodies = [claim_body(session(w.register(client))) for w in scenario.workers]
        job = enqueue(client, scenario)
        program = (
            "import json,sys,httpx; x=json.loads(sys.stdin.readline()); "
            "print('ready',flush=True); sys.stdin.readline(); "
            "r=httpx.post(x[0],headers=x[1],json=x[2],timeout=8); "
            "print(json.dumps([r.status_code,r.json()]))"
        )
        children = []
        try:
            for worker, body in zip(scenario.workers, bodies, strict=True):
                child = subprocess.Popen(
                    [sys.executable, "-c", program],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                )
                children.append(child)
                assert child.stdin and child.stdout
                child.stdin.write(
                    json.dumps([str(client.base_url.join(CLAIM)), worker.auth, body])
                    + "\n"
                )
                child.stdin.flush()
            for child in children:
                assert child.stdout and child.stdout.readline().strip() == "ready"
            # Force both HTTP requests into PostgreSQL before releasing the quota row.
            with (
                psycopg.connect(scenario.seeded.admin, connect_timeout=3) as holder,
                psycopg.connect(
                    scenario.seeded.admin, connect_timeout=3, autocommit=True
                ) as observer,
            ):
                holder.execute(
                    "SELECT id FROM moleculeflow.tenants WHERE id=%s FOR NO KEY UPDATE",
                    (TENANT,),
                )
                for child in children:
                    assert child.stdin
                    child.stdin.write("go\n")
                    child.stdin.flush()
                deadline = monotonic() + 3.5
                blocked: list[tuple[Any, ...]] = []
                while monotonic() < deadline:
                    blocked = observer.execute(
                        "SELECT pid FROM pg_stat_activity "
                        "WHERE datname=current_database() "
                        "AND query LIKE 'SELECT moleculeflow.claim_worker%' "
                        "AND wait_event_type='Lock'"
                    ).fetchall()
                    if len(blocked) == 2:
                        break
                    sleep(0.02)
                assert len(blocked) == 2, blocked
            responses = []
            for child in children:
                output, _ = child.communicate(timeout=12)
                assert child.returncode == 0
                status, value = json.loads(output)
                responses.append(httpx.Response(status, json=value))
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
        assigned = [g for response in responses for g in grants(response)]
        assert len(assigned) == 1
        grant = assigned[0]
        assert grant["job_id"] == job and grant["disposition"] == "ACTIVE"
        assert grant["fence"] == grant["occupant_generation"] == "1"
        assert (
            sha256(rfc8785.dumps(grant["manifest"])).hexdigest()
            == grant["manifest_sha256"]
        )
        assert scenario.counts() == (1, 2, 1, 1)
        assert scenario.read(
            "SELECT j.state, j.fence, j.attempt_count, j.current_attempt_id::text, "
            "a.job_id::text, a.fence, a.manifest_sha256, "
            "a.lease_expires_at > clock_timestamp(), s.occupant_attempt_id::text "
            "FROM moleculeflow.jobs j JOIN moleculeflow.attempts a "
            "ON a.id=j.current_attempt_id JOIN moleculeflow.worker_slots s "
            "ON s.slot_id=a.slot_id"
        ) == [
            (
                "RUNNING",
                1,
                1,
                grant["attempt_id"],
                job,
                1,
                grant["manifest_sha256"],
                True,
                grant["attempt_id"],
            )
        ]
        assert scenario.read(
            "SELECT event_seq, type, attempt_id::text FROM moleculeflow.events "
            "ORDER BY event_seq"
        ) == [(1, "JOB_ACCEPTED", None), (2, "ATTEMPT_CLAIMED", grant["attempt_id"])]
        print(
            f"worker PIDs {[child.pid for child in children]} raced job {job}; "
            f"DB PIDs {[row[0] for row in blocked]}; "
            f"one live attempt {grant['attempt_id']}, two committed receipts"
        )


def test_t201_lost_response_replays_after_restart(scenario: Scenario) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        registered = session(worker.register(client))
        body = claim_body(registered)
        empty = claim_body(registered)
        assert grants(claim(client, worker, empty)) == []
        job = enqueue(client, scenario)
        assert grants(claim(client, worker, empty)) == []

    app = create_app(scenario.settings)

    async def drop_response(scope: Scope, receive: Receive, send: Send) -> None:
        async def drop(message: Message) -> None:
            if scope["type"] == "http" and message["type"] == "http.response.start":
                assert message["status"] == 200
                raise ConnectionResetError("discarded committed claim response")
            await send(message)

        await app(scope, receive, drop)

    with TestClient(drop_response) as client, pytest.raises(ConnectionResetError):
        claim(client, worker, body)
    durable = (
        "SELECT s.session_id::text, r.request_id::text, r.attempt_id::text, "
        "a.manifest_bytes, a.lease_expires_at, a.occupant_generation "
        "FROM moleculeflow.claim_receipts r JOIN moleculeflow.worker_sessions s "
        "ON s.session_id = r.session_id "
        "JOIN moleculeflow.attempts a ON a.id=r.attempt_id"
    )
    snapshot = scenario.read(durable)
    assert len(snapshot) == 1 and snapshot[0][:2] == (
        registered["worker_session_id"],
        body["request_id"],
    )
    compose = compose_command()
    subprocess.run([*compose, "restart", "postgres"], check=True, timeout=40)
    subprocess.run(
        [*compose, "up", "-d", "--wait", "--wait-timeout", "45", "postgres"],
        check=True,
        timeout=55,
    )
    port = compose_port()
    updates = {}
    for name in ("database_dsn", "artifact_database_dsn", "worker_database_dsn"):
        updates[name] = SecretStr(
            make_conninfo(
                getattr(scenario.settings, name).get_secret_value(), port=port
            )
        )
    settings = scenario.settings.model_copy(update=updates)
    with TestClient(create_app(settings)) as client:
        assert session(worker.register(client))["worker_session_id"] == snapshot[0][0]
        replay = grants(claim(client, worker, body))
        assert len(replay) == 1 and replay[0]["attempt_id"] == snapshot[0][2]
        assert replay[0]["job_id"] == job and replay[0]["disposition"] == "ACTIVE"
        assert rfc8785.dumps(replay[0]["manifest"]) == snapshot[0][3]
        assert grants(claim(client, worker, empty)) == []
    restarted = Scenario(
        Seeded(
            make_conninfo(scenario.seeded.admin, port=port),
            settings,
            scenario.seeded.root,
            scenario.seeded.reconciler_dsn,
        ),
        settings,
        scenario.workers,
    )
    assert restarted.read(durable) == snapshot
    assert restarted.counts() == (1, 2, 1, 1)
    print(
        f"restart replay preserved session {snapshot[0][0]}, attempt {snapshot[0][2]} "
        "and the empty receipt after connection closure"
    )


def test_t201_skip_locked_and_tenant_capacity(scenario: Scenario) -> None:
    worker, second = scenario.workers
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        second_identity = session(second.register(client))
        first_job = enqueue(client, scenario, key="first")
        second_job = enqueue(client, scenario, key="second")
        with psycopg.connect(scenario.seeded.admin, connect_timeout=3) as blocker:
            blocker.execute(
                "SELECT 1 FROM moleculeflow.jobs WHERE id=%s FOR UPDATE", (first_job,)
            )
            (selected,) = grants(claim(client, worker, claim_body(identity)))
            assert selected["job_id"] == second_job
        assert grants(claim(client, second, claim_body(second_identity))) == []
    assert scenario.read(
        "SELECT id::text, state FROM moleculeflow.jobs ORDER BY created_at"
    ) == [(first_job, "QUEUED"), (second_job, "RUNNING")]
    assert scenario.counts() == (1, 2, 1, 1)
    print(f"SKIP LOCKED bypassed {first_job}; tenant capacity held it QUEUED")


def test_t201_replay_is_revoked_by_fence_change_or_expiry(scenario: Scenario) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        job = enqueue(client, scenario, max_runtime_seconds=30)
        body = claim_body(identity)
        (original,) = grants(claim(client, worker, body))
        assert original["lease_expires_at"] == original["attempt_deadline_at"]
        with psycopg.connect(scenario.seeded.admin, connect_timeout=3) as db:
            db.execute("UPDATE moleculeflow.jobs SET fence=2 WHERE id=%s", (job,))
        assert grants(claim(client, worker, body)) == [
            original | {"disposition": "REVOKED"}
        ]
        with psycopg.connect(scenario.seeded.admin, connect_timeout=3) as db:
            db.execute("UPDATE moleculeflow.jobs SET fence=1 WHERE id=%s", (job,))
            db.execute(
                "UPDATE moleculeflow.attempts "
                "SET started_at=clock_timestamp()-interval '2s', "
                "lease_expires_at=clock_timestamp()-interval '1s' WHERE id=%s",
                (original["attempt_id"],),
            )
        (expired,) = grants(claim(client, worker, body))
        assert expired["disposition"] == "REVOKED"
        assert expired["attempt_id"] == original["attempt_id"]
        error(claim(client, worker, claim_body(identity)), 409)
        with psycopg.connect(scenario.seeded.admin, connect_timeout=3) as db:
            db.execute("UPDATE moleculeflow.worker_slots SET active=false")
        error(claim(client, worker, body), 401)
    assert scenario.counts() == (1, 1, 1, 1)
    print("fence mismatch and DB-time expiry revoked replay; occupancy stayed reserved")


def test_t201_replacement_quarantines_occupant_and_fences_old_boot(
    scenario: Scenario,
) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        original = session(worker.register(client))
        enqueue(client, scenario)
        body = claim_body(original)
        (first,) = grants(claim(client, worker, body))
        replacement_boot = str(uuid4())
        replacement = session(worker.register(client, boot_id=replacement_boot))
        assert replacement["worker_epoch"] == "2"
        assert replacement["worker_session_id"] != original["worker_session_id"]
        assert replacement["slot_state"] == "QUARANTINED"
        assert (
            session(worker.register(client))["worker_session_id"]
            == original["worker_session_id"]
        )
        assert (
            session(worker.register(client, boot_id=replacement_boot))[
                "worker_session_id"
            ]
            == replacement["worker_session_id"]
        )
        (replay,) = grants(claim(client, worker, body))
        assert replay == first | {"disposition": "REVOKED"}
        error(claim(client, worker, claim_body(original)), 409, "STALE_LEASE")
        error(
            claim(client, worker, claim_body(replacement) | {"worker_epoch": "1"}),
            409,
            "STALE_LEASE",
        )
        error(
            claim(
                client,
                worker,
                claim_body(replacement) | {"request_id": body["request_id"]},
            ),
            409,
        )
        error(claim(client, worker, claim_body(replacement)), 409)
    assert scenario.read(
        "SELECT slot_state, occupant_generation, occupant_attempt_id::text, "
        "worker_epoch "
        "FROM moleculeflow.worker_slots WHERE slot_id=%s",
        original["slot_id"],
    ) == [("QUARANTINED", 1, first["attempt_id"], 2)]
    assert scenario.counts() == (1, 1, 1, 1)
    print("epoch 1 rejected for fresh work; epoch 2 preserved quarantined generation 1")


def test_t201_authorization_and_pool_isolation(scenario: Scenario) -> None:
    worker, other = scenario.workers
    with TestClient(create_app(scenario.settings)) as client:
        error(
            client.post(
                REGISTER,
                headers={"Authorization": f"Bearer {TOKEN}"},
                json=worker.inventory,
            ),
            401,
        )
        error(worker.register(client, worker_id=other.inventory["worker_id"]), 403)
        error(worker.register(client, slot_id=other.inventory["slot_id"]), 403)
        error(worker.register(client, pool="other-pool"), 403)
        error(worker.register(client, model_version_ids=[str(uuid4())]), 403)
        error(worker.register(client, runtime_sha256="d" * 64), 403)
        error(
            worker.register(
                client, reported_resources=RESOURCES | {"cpu_millicores": 1001}
            ),
            403,
        )
        error(
            worker.register(client, reported_resources=RESOURCES | {"gpu_count": 1}),
            403,
        )
        current = session(worker.register(client))
        session(other.register(client))
        body = claim_body(current)
        error(claim(client, other, body), 403)
        error(
            claim(client, worker, body | {"slot_id": other.inventory["slot_id"]}), 403
        )
        error(claim(client, worker, body | {"tenant_id": str(TENANT)}), 422)
        error(
            worker.register(
                client, reported_resources=RESOURCES | {"cpu_millicores": 900}
            ),
            409,
            "IDEMPOTENCY_CONFLICT",
        )
        other_input = scenario.seeded.artifact(uuid4(), OTHER)
        job = enqueue(client, scenario, tenant_token=OTHER_TOKEN, inputs=[other_input])
        assert grants(claim(client, worker, body)) == []
        error(client.get(f"/v1/jobs/{job}", headers=worker.auth), 401)
    assert scenario.read(
        "SELECT state, fence, current_attempt_id FROM moleculeflow.jobs WHERE id=%s",
        job,
    ) == [("QUEUED", 0, None)]
    assert scenario.counts() == (0, 1, 0, 0)


def test_t201_same_request_race_and_receipt_failure_rollback(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = scenario.workers[0]
    execute_guard = claims.execute_guard

    async def fail_after_receipt(
        cursor: Cursor,
        statement: LiteralString,
        arguments: tuple[object, ...],
    ) -> claims.Row:
        result = await execute_guard(cursor, statement, arguments)
        assert len(result["grants"]) == 1
        # The database aborts after it has seen the real transition and receipt.
        await cursor.execute("SELECT 1/0")
        return result

    with TestClient(create_app(scenario.settings)) as client:
        body = claim_body(session(worker.register(client)))
        job = enqueue(client, scenario)
        with monkeypatch.context() as patch:
            patch.setattr(claims, "execute_guard", fail_after_receipt)
            error(claim(client, worker, body), 503)
        assert scenario.counts() == (0, 0, 0, 0)
        assert scenario.read("SELECT used FROM moleculeflow.claim_receipt_budget") == [
            (0,)
        ]
        assert scenario.read(
            "SELECT state, fence, current_attempt_id, attempt_count "
            "FROM moleculeflow.jobs WHERE id=%s",
            job,
        ) == [("QUEUED", 0, None, 0)]
        assert scenario.read(
            "SELECT slot_state, occupant_generation FROM moleculeflow.worker_slots "
            "WHERE slot_id=%s",
            body["slot_id"],
        ) == [("IDLE", 0)]
        barrier = Barrier(2)

        def poll() -> httpx.Response:
            barrier.wait(timeout=5)
            return claim(client, worker, body)

        with ThreadPoolExecutor(max_workers=2) as threads:
            one, two = threads.submit(poll), threads.submit(poll)
            first, second = (
                grants(one.result(timeout=10)),
                grants(two.result(timeout=10)),
            )
        assert len(first) == 1 and first == second
        assert first[0]["job_id"] == job
        error(
            claim(client, worker, body | {"max_jobs": 2}), 409, "IDEMPOTENCY_CONFLICT"
        )
        assert scenario.counts() == (1, 1, 1, 1)
    print(
        "injected SQL failure after receipt rolled back all writes; "
        "two retries shared one receipt"
    )


def test_t201_epoch_fence_and_generation_exhaustion(scenario: Scenario) -> None:
    worker, other = scenario.workers
    with TestClient(create_app(scenario.settings)) as client:
        identity = session(worker.register(client))
        current = session(other.register(client))
        job = enqueue(client, scenario)
        body = claim_body(identity)
        with psycopg.connect(scenario.seeded.admin, connect_timeout=3) as db:
            db.execute(
                "UPDATE moleculeflow.jobs SET fence=%s WHERE id=%s", (BIGINT_MAX, job)
            )
        error(claim(client, worker, body), 409)
        with psycopg.connect(scenario.seeded.admin, connect_timeout=3) as db:
            db.execute("UPDATE moleculeflow.jobs SET fence=0 WHERE id=%s", (job,))
            db.execute(
                "UPDATE moleculeflow.worker_slots "
                "SET occupant_generation=%s WHERE slot_id=%s",
                (BIGINT_MAX, current["slot_id"]),
            )
            db.execute(
                "UPDATE moleculeflow.worker_sessions "
                "SET worker_epoch=%s WHERE session_id=%s",
                (BIGINT_MAX, identity["worker_session_id"]),
            )
            db.execute(
                "UPDATE moleculeflow.worker_slots SET worker_epoch=%s WHERE slot_id=%s",
                (BIGINT_MAX, identity["slot_id"]),
            )
        error(claim(client, other, claim_body(current)), 409)
        error(worker.register(client, boot_id=str(uuid4())), 409)
        error(claim(client, worker, body | {"worker_epoch": str(BIGINT_MAX + 1)}), 422)
    assert scenario.counts() == (0, 0, 0, 0)
    assert scenario.read(
        "SELECT state, fence FROM moleculeflow.jobs WHERE id=%s", job
    ) == [("QUEUED", 0)]


def test_t201_upgrade_preserves_003_and_rolls_back_004_failure(
    database: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, _ = database
    ledger_sql = (
        "SELECT version, checksum_sha256, applied_at "
        "FROM moleculeflow_meta.schema_migrations ORDER BY version"
    )
    with psycopg.connect(admin, connect_timeout=3) as db:
        db.execute("SET LOCAL search_path = pg_catalog")
        paths = sorted(Path("migrations").glob("00[0-3]_*.sql"))
        assert len(paths) == 4
        for version, path in enumerate(paths):
            contents = path.read_bytes()
            db.execute(contents.decode())
            db.execute(
                "INSERT INTO moleculeflow_meta.schema_migrations "
                "(version, checksum_sha256) VALUES (%s,%s)",
                (version, sha256(contents).hexdigest()),
            )
        before = db.execute(ledger_sql).fetchall()
        db.commit()
        original = migrations._execute_worker_claims

        def fail_after_ddl(
            connection: psycopg.Connection[tuple[object, ...]], script: str
        ) -> None:
            original(connection, script)
            connection.execute("SELECT 1/0")

        with monkeypatch.context() as patch:
            patch.setattr(migrations, "_execute_worker_claims", fail_after_ddl)
            with pytest.raises(psycopg.errors.DivisionByZero):
                migrations.migrate(db)
        assert db.execute(ledger_sql).fetchall() == before
        assert db.execute("SELECT to_regclass('moleculeflow.attempts')").fetchone() == (
            None,
        )
        db.commit()
        assert migrations.migrate(db)
        assert not migrations.migrate(db)
        after = db.execute(ledger_sql).fetchall()
        assert after[:4] == before
        assert [row[:2] for row in after] == migrations.SUPPORTED
        db.execute(
            "UPDATE moleculeflow_meta.schema_migrations "
            "SET checksum_sha256=%s WHERE version=4",
            ("e63f28744c6e5d290f1ef8f2ade4d2ac5be8abb7e394e4a1b2b8cb6b14190770",),
        )
        db.commit()
        with pytest.raises(migrations.MigrationError, match="checksum mismatch"):
            migrations.migrate(db)
        print(
            "004 DDL failure preserved the 003 ledger; retry applied 004 exactly once"
        )


def test_t201_replay_waits_for_model_revocation(scenario: Scenario) -> None:
    worker = scenario.workers[0]
    with TestClient(create_app(scenario.settings)) as client:
        enqueue(client, scenario)
        identity = session(worker.register(client))
        body = claim_body(identity)
        assert grants(claim(client, worker, body))[0]["disposition"] == "ACTIVE"
        with psycopg.connect(scenario.seeded.admin) as db:
            db.execute(
                "DELETE FROM moleculeflow.worker_models WHERE worker_id = %s",
                (worker.inventory["worker_id"],),
            )
            db.commit()
        replay = grants(claim(client, worker, body))
        assert replay[0]["disposition"] == "REVOKED"


def test_t201_locked_tenant_does_not_block_other_tenant(
    scenario: Scenario,
) -> None:
    worker = scenario.workers[0]
    with psycopg.connect(scenario.seeded.admin) as db:
        db.execute(
            "INSERT INTO moleculeflow.worker_pool_tenants VALUES (%s, %s)",
            ("trusted-cpu", OTHER),
        )
        db.commit()
    with TestClient(create_app(scenario.settings)) as client:
        enqueue(client, scenario, key="first")
        other_input = scenario.seeded.artifact(uuid4(), OTHER)
        other_job = enqueue(
            client,
            scenario,
            key="second",
            tenant_token=OTHER_TOKEN,
            inputs=[other_input],
        )
        identity = session(worker.register(client))
        with psycopg.connect(scenario.seeded.admin) as db:
            db.execute(
                "SELECT id FROM moleculeflow.tenants WHERE id = %s FOR NO KEY UPDATE",
                (TENANT,),
            )
            result = grants(claim(client, worker, claim_body(identity)))
            db.rollback()
        assert result and result[0]["job_id"] == other_job
