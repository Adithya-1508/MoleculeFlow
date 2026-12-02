import asyncio
import json
import os
import socket
import stat
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from queue import Queue
from secrets import token_hex
from tempfile import NamedTemporaryFile
from threading import Barrier, Event
from time import monotonic
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb
from pydantic import SecretStr
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from moleculeflow import migrations
from moleculeflow.api import create_app, database_pool
from moleculeflow.settings import Settings
from src.moleculeflow.api import jobs, lifecycle
from src.moleculeflow.artifacts import local
from src.moleculeflow.artifacts.reconcile import reconcile
from src.moleculeflow.db import artifacts, submission

pytestmark = pytest.mark.m1
TENANT = UUID("10000000-0000-4000-8000-000000000001")
OTHER = UUID("10000000-0000-4000-8000-000000000002")
MODEL = UUID("11111111-1111-4111-8111-111111111111")
INPUT = UUID("22222222-2222-4222-8222-222222222222")
TOKEN = "a" * 32
OTHER_TOKEN = "b" * 32
OPERATOR = "c" * 32
PAYLOAD = b"moleculeflow durable test bytes"
RESOURCES = dict(
    cpu_millicores=1000, memory_bytes=268435456, gpu_count=0, gpu_memory_bytes=0
)
MODEL_METADATA = {
    "name": "Deterministic mock",
    "version": "1",
    "license_id": "Apache-2.0",
    "supports_batch": False,
    "max_batch_size": 1,
}
SCHEMAS = json.loads(Path("contracts/schemas/schema-bundle.json").read_text())["$defs"]


@pytest.fixture
def database() -> Iterator[tuple[str, str]]:
    admin = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_ADMIN_DSN"], port=compose_port()
    )
    name = f"t101_{uuid4().hex}"
    identifier = sql.Identifier(name)
    with psycopg.connect(admin, autocommit=True, connect_timeout=3) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(identifier))
    try:
        yield make_conninfo(admin, dbname=name), name
    finally:
        # Restart can rebind the original ephemeral Compose port.
        current = make_conninfo(admin, port=compose_port())
        with psycopg.connect(current, autocommit=True, connect_timeout=3) as cleanup:
            cleanup.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(identifier))


def compose_command() -> list[str]:
    return [
        "docker",
        "compose",
        "-f",
        "deploy/compose.yaml",
        "-p",
        os.environ["MOLECULEFLOW_TEST_COMPOSE_PROJECT"],
    ]


def compose_port() -> str:
    endpoint = subprocess.check_output(
        [*compose_command(), "port", "postgres", "5432"], text=True, timeout=5
    )
    return endpoint.strip().rsplit(":", 1)[1]


def check_schema(name: str, instance: object) -> None:
    Draft202012Validator(
        {"$ref": f"#/$defs/{name}", "$defs": SCHEMAS},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    ).validate(instance)


def error(response: httpx.Response, status: int, code: str | None = None) -> None:
    assert response.status_code == status, response.text
    check_schema("Error", response.json())
    if code is not None:
        assert response.json()["code"] == code
    if status in (429, 503):
        assert 1 <= int(response.headers["Retry-After"]) <= 60


@dataclass(frozen=True)
class Seeded:
    admin: str
    settings: Settings
    root: Path
    reconciler_dsn: SecretStr

    def artifact(
        self,
        artifact: UUID,
        tenant: UUID = TENANT,
        content: bytes = PAYLOAD,
        state: str = "VERIFIED",
        purpose: str = "INPUT",
    ) -> dict[str, str]:
        digest = sha256(content).hexdigest()
        with (self.root / artifact.hex).open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        directory = os.open(self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY"))
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        with psycopg.connect(self.admin, connect_timeout=3) as conn:
            conn.execute(
                "INSERT INTO moleculeflow.artifacts "
                "(id, tenant_id, purpose, sha256, size_bytes, media_type, storage_key, "
                "state, verified_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,"
                "CASE WHEN %s = 'VERIFIED' THEN clock_timestamp() END)",
                (
                    artifact,
                    tenant,
                    purpose,
                    digest,
                    len(content),
                    "application/octet-stream",
                    artifact.hex,
                    state,
                    state,
                ),
            )
        return {"artifact_id": str(artifact), "sha256": digest}

    def body(self) -> dict[str, Any]:
        return {
            "model_version_id": str(MODEL),
            "config": {},
            "inputs": [
                {"artifact_id": str(INPUT), "sha256": sha256(PAYLOAD).hexdigest()}
            ],
        }

    def counts(self) -> tuple[object, ...] | None:
        with psycopg.connect(self.admin, connect_timeout=3) as conn:
            return conn.execute(
                "SELECT (SELECT count(*) FROM moleculeflow.jobs), "
                "(SELECT count(*) FROM moleculeflow.job_inputs), "
                "(SELECT count(*) FROM moleculeflow.submission_keys), "
                "(SELECT count(*) FROM moleculeflow.events WHERE type = 'JOB_ACCEPTED')"
            ).fetchone()


@pytest.fixture
def seeded(database: tuple[str, str], tmp_path: Path) -> Seeded:
    admin, name = database
    with psycopg.connect(admin, connect_timeout=3) as conn:
        assert migrations.migrate(conn)
        conn.execute(
            "INSERT INTO moleculeflow.tenants (id) VALUES (%s),(%s)", (TENANT, OTHER)
        )
        conn.execute(
            "INSERT INTO moleculeflow.models (id, model_id, model_sha256, adapter_id, "
            "adapter_sha256, config_schema_id, resources, max_runtime_seconds, "
            "manifest) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,60,%s)",
            (
                MODEL,
                "mock-sha256-v1",
                "a" * 64,
                "mock",
                "b" * 64,
                "mock-config-v1",
                Jsonb(RESOURCES),
                Jsonb(MODEL_METADATA),
            ),
        )
    claims = {
        TOKEN: {"tenant_id": str(TENANT), "role": "tenant"},
        OTHER_TOKEN: {"tenant_id": str(OTHER), "role": "tenant"},
        OPERATOR: {"role": "operator"},
    }
    writer = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_SUBMISSION_DSN"], dbname=name, port=compose_port()
    )
    artifact_writer = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_ARTIFACT_DSN"], dbname=name, port=compose_port()
    )
    settings = Settings(
        database_dsn=SecretStr(writer),
        artifact_database_dsn=SecretStr(artifact_writer),
        artifact_root=tmp_path,
        tenant_tokens=SecretStr(json.dumps(claims)),
        cursor_key=SecretStr(Fernet.generate_key().decode()),
    )
    reconciler = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_RECONCILER_DSN"], dbname=name, port=compose_port()
    )
    fixture = Seeded(admin, settings, tmp_path, SecretStr(reconciler))
    fixture.artifact(INPUT)
    return fixture


def headers(key: str = "job", token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": key}


def submit(
    client: httpx.Client,
    seeded: Seeded,
    key: str = "job",
    token: str = TOKEN,
    **changes: Any,
) -> httpx.Response:
    return client.post(
        "/v1/jobs", headers=headers(key, token), json=seeded.body() | changes
    )


def test_t101_route_requires_authentication() -> None:
    with TestClient(create_app(Settings())) as client:
        error(client.post("/v1/jobs", json={}), 401)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/jobs"),
        ("GET", f"/v1/jobs/{MODEL}"),
        ("POST", f"/v1/jobs/{MODEL}/cancel"),
        ("GET", "/v1/models"),
    ],
)
def test_t103_routes_require_authentication(method: str, path: str) -> None:
    with TestClient(create_app(Settings())) as client:
        error(client.request(method, path), 401, "UNAUTHENTICATED")


@pytest.mark.parametrize("key", [None, SecretStr("invalid")])
def test_t103_cursor_configuration_fails_closed(
    seeded: Seeded, key: SecretStr | None
) -> None:
    config = seeded.settings.model_copy(update={"cursor_key": key})
    with TestClient(create_app(config)) as client:
        error(client.get("/v1/jobs", headers=headers()), 503, "STORAGE_UNAVAILABLE")


def test_t103_model_catalog(seeded: Seeded) -> None:
    with (
        TestClient(create_app(seeded.settings)) as client,
        psycopg.connect(seeded.admin, autocommit=True) as db,
    ):
        response = client.get("/v1/models", headers=headers())
        assert response.status_code == 200
        check_schema("ModelList", response.json())
        assert response.json()["items"][0] == MODEL_METADATA | {
            "model_version_id": str(MODEL),
            "model_sha256": "a" * 64,
            "adapter_sha256": "b" * 64,
            "config_schema_id": "mock-config-v1",
            "resources": RESOURCES,
            "max_runtime_seconds": 60,
            "status": "ENABLED",
        }
        error(client.get("/v1/models", headers=headers(token=OPERATOR)), 403)
        db.execute(
            "UPDATE moleculeflow.tenants SET active = false WHERE id = %s", (OTHER,)
        )
        error(client.get("/v1/models", headers=headers(token=OTHER_TOKEN)), 403)
        db.execute("UPDATE moleculeflow.models SET manifest = '{}'")
        error(client.get("/v1/models", headers=headers()), 503, "STORAGE_UNAVAILABLE")
        db.execute("UPDATE moleculeflow.models SET enabled = false")
        assert client.get("/v1/models", headers=headers()).json() == {"items": []}


def test_t103_live_quickstart_cancel_and_restart(seeded: Seeded) -> None:
    with api_process(seeded.settings) as client:
        catalog = client.get("/v1/models", headers=headers())
        assert catalog.status_code == 200
        model = catalog.json()["items"][0]["model_version_id"]
        upload = client.post(
            "/v1/artifacts", headers=upload_headers(), content=b"t103 fixture"
        )
        assert upload.status_code == 201
        ref = {key: upload.json()[key] for key in ("artifact_id", "sha256")}
        request = {
            "model_version_id": model,
            "inputs": [ref],
            "deadline_at": "2026-12-01T12:00:00.123456789Z",
        }
        created = submit(client, seeded, **request)
        assert created.status_code == 201
        path = created.headers["Location"]
        initial = client.get(path, headers=headers()).json()
        check_schema("Job", initial)
        assert initial == created.json()
        assert submit(client, seeded, **request).json() == initial
        error(submit(client, seeded, **request, priority=3), 409)
        error(client.get(path, headers=headers(token=OTHER_TOKEN)), 404, "NOT_FOUND")
        error(client.get(f"/v1/jobs/{uuid4()}", headers=headers()), 404, "NOT_FOUND")
        error(client.get("/v1/jobs/invalid", headers=headers()), 404, "NOT_FOUND")
        error(
            client.post(
                path + "/cancel",
                headers=headers(token=OTHER_TOKEN),
                json={"reason": "fixture"},
            ),
            404,
            "NOT_FOUND",
        )
        for invalid in (
            {},
            {"reason": ""},
            {"reason": 1},
            {"reason": "x" * 513},
            {"reason": "fixture", "extra": True},
        ):
            error(client.post(path + "/cancel", headers=headers(), json=invalid), 422)
        assert submit(client, seeded, "second", **request).status_code == 201
        page = client.get("/v1/jobs", headers=headers(), params={"limit": 1}).json()
        cursor = page["next_cursor"]

        cancelled = client.post(
            path + "/cancel", headers=headers(), json={"reason": "fixture"}
        )
        assert cancelled.status_code == 200
        final = cancelled.json()
        assert final == initial | {
            "state": "CANCELLED",
            "updated_at": final["updated_at"],
        }
        assert (
            client.post(
                path + "/cancel",
                headers=headers(),
                json={"reason": "different fixture"},
            ).json()
            == final
        )
        assert submit(client, seeded, **request).json() == final

    compose = compose_command()
    subprocess.run([*compose, "restart", "postgres"], check=True, timeout=40)
    subprocess.run(
        [*compose, "up", "-d", "--wait", "--wait-timeout", "45", "postgres"],
        check=True,
        timeout=55,
    )
    assert seeded.settings.database_dsn and seeded.settings.artifact_database_dsn
    port = compose_port()
    renewed = seeded.settings.model_copy(
        update={
            key: SecretStr(make_conninfo(secret.get_secret_value(), port=port))
            for key, secret in (
                ("database_dsn", seeded.settings.database_dsn),
                ("artifact_database_dsn", seeded.settings.artifact_database_dsn),
            )
        }
    )
    with api_process(renewed) as client:
        assert client.get(path, headers=headers()).json() == final
        continuation = client.get(
            "/v1/jobs", headers=headers(), params={"cursor": cursor}
        )
        assert continuation.json() == {"items": [final]}
        assert (
            client.get(
                f"/v1/artifacts/{ref['artifact_id']}/content", headers=headers()
            ).content
            == b"t103 fixture"
        )
    with psycopg.connect(make_conninfo(seeded.admin, port=port)) as db:
        job = final["job_id"]
        persisted = db.execute(
            """
            SELECT j.manifest_bytes, j.terminal_at, k.expires_at, i.artifact_id
            FROM moleculeflow.jobs j
            JOIN moleculeflow.submission_keys k ON k.job_id = j.id
            JOIN moleculeflow.job_inputs i ON i.job_id = j.id WHERE j.id = %s
        """,
            (job,),
        ).fetchone()
        assert persisted is not None
        manifest, terminal, expiry, artifact = persisted
        assert sha256(manifest).hexdigest() == final["manifest_sha256"]
        assert str(artifact) == ref["artifact_id"]
        assert expiry == terminal + timedelta(hours=24)
        events = db.execute(
            """
            SELECT event_seq, type, reason, metadata, occurred_at
            FROM moleculeflow.events WHERE job_id = %s ORDER BY event_seq
        """,
            (job,),
        ).fetchall()
        assert [row[:2] for row in events] == [
            (1, "JOB_ACCEPTED"),
            (2, "JOB_CANCELLED"),
        ]
        assert events[-1][2:] == (
            "TENANT_CANCELLED",
            {"actor_tenant_id": str(TENANT)},
            terminal,
        )
        print(
            "Live T103 restart preserved two events and a 24h retention extension "
            f"for {job}"
        )


def test_t103_keyset_and_cursor_binding(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (
        TestClient(create_app(seeded.settings)) as client,
        psycopg.connect(seeded.admin, autocommit=True) as db,
    ):
        created = submit(client, seeded).json()
        db.execute(
            """
            INSERT INTO moleculeflow.jobs (
                id, tenant_id, model_version_id, model_sha256, manifest_version,
                manifest_bytes, manifest_sha256, max_runtime_seconds, priority,
                created_at
            )
            SELECT gen_random_uuid(), tenant_id, model_version_id, model_sha256,
                manifest_version, manifest_bytes, manifest_sha256, max_runtime_seconds,
                priority,
                '2000-01-01T12:00:00.123456Z'::timestamptz
                    + mod(i, 2) * interval '1 microsecond'
            FROM moleculeflow.jobs CROSS JOIN generate_series(1, 201) AS g(i)
            WHERE id = %s
        """,
            (created["job_id"],),
        )
        expected = [
            str(row[0])
            for row in db.execute(
                "SELECT id FROM moleculeflow.jobs ORDER BY created_at DESC, id DESC"
            ).fetchall()
        ]
        path = "/v1/jobs"
        assert len(client.get(path, headers=headers()).json()["items"]) == 50
        assert (
            len(
                client.get(path, headers=headers(), params={"limit": 200}).json()[
                    "items"
                ]
            )
            == 200
        )
        for params in (
            {"limit": 0},
            {"limit": 201},
            {"limit": "x"},
            {"state": "queued"},
        ):
            error(
                client.get(path, headers=headers(), params=params),
                400,
                "INVALID_REQUEST",
            )

        monkeypatch.setattr(lifecycle, "time", lambda: 1000)
        filter_ = {"state": "QUEUED"}
        first = client.get(
            path, headers=headers(), params=filter_ | {"limit": "2"}
        ).json()
        check_schema("JobList", first)
        assert [j["job_id"] for j in first["items"]] == expected[:2]
        cursor = first["next_cursor"]
        assert seeded.settings.cursor_key is not None
        cipher = Fernet(seeded.settings.cursor_key.get_secret_value().encode())
        payload = json.loads(cipher.decrypt(cursor))
        assert payload[4] == "2000-01-01T12:00:00.123457Z"
        assert payload[6] == 87400
        wrong_endpoint = cipher.encrypt(
            json.dumps([1, "/v1/models", *payload[2:]]).encode()
        ).decode()
        for token in (
            "X" + cursor[1:],
            cursor + "!",
            "a" * 2049,
            "",
            "garbled",
            wrong_endpoint,
        ):
            error(
                client.get(path, headers=headers(), params=filter_ | {"cursor": token}),
                400,
                "INVALID_CURSOR",
            )
        error(
            client.get(path, headers=headers(), params={"cursor": cursor}),
            400,
            "INVALID_CURSOR",
        )
        error(
            client.get(
                path,
                headers=headers(token=OTHER_TOKEN),
                params=filter_ | {"cursor": cursor},
            ),
            400,
            "INVALID_CURSOR",
        )

        # A committed submission ahead of the anchor appears on a new first page.
        db.execute("UPDATE moleculeflow.tenants SET max_outstanding_jobs = 500")
        arrival = submit(client, seeded, "arrival").json()["job_id"]
        seen = [item["job_id"] for item in first["items"]]
        monkeypatch.setattr(lifecycle, "time", lambda: 2000)
        while cursor:
            page = client.get(
                path,
                headers=headers(),
                params=filter_ | {"limit": "29", "cursor": cursor},
            ).json()
            seen.extend(item["job_id"] for item in page["items"])
            cursor = page.get("next_cursor")
            if cursor:
                assert json.loads(cipher.decrypt(cursor))[6] == 87400
        assert seen == expected
        assert (
            client.get(path, headers=headers(), params={"limit": 1}).json()["items"][0][
                "job_id"
            ]
            == arrival
        )
        monkeypatch.setattr(lifecycle, "time", lambda: 87400)
        error(
            client.get(
                path,
                headers=headers(),
                params=filter_ | {"cursor": first["next_cursor"]},
            ),
            400,
            "INVALID_CURSOR",
        )
        plan = db.execute(
            """
            EXPLAIN (COSTS OFF) SELECT id FROM moleculeflow.jobs WHERE tenant_id = %s
            AND (created_at,id) < (%s,%s) ORDER BY created_at DESC, id DESC LIMIT 2
        """,
            (TENANT, payload[4], payload[5]),
        ).fetchall()
        assert "jobs_tenant_listing" in str(plan)
        print(f"Keyset plan: {plan}; traversed {len(seen)} distinct jobs")


def test_t103_unavailable_database_uses_bounded_dependency_error(
    seeded: Seeded,
) -> None:
    config = seeded.settings.model_copy(
        update={
            "database_dsn": SecretStr(make_conninfo(host="127.0.0.1", port=1)),
            "operation_timeout_seconds": 1,
        }
    )
    with TestClient(create_app(config)) as client:
        started = monotonic()
        error(
            client.post(
                f"/v1/jobs/{MODEL}/cancel",
                headers=headers(),
                json={"reason": "fixture"},
            ),
            503,
            "STORAGE_UNAVAILABLE",
        )
        elapsed = monotonic() - started
        assert elapsed < 3
        print(f"T103 unavailable database returned 503 after {elapsed:.3f}s")


@pytest.mark.parametrize("contender", ["cancel", "submit"])
def test_t103_cancellation_race(seeded: Seeded, contender: str) -> None:
    assert seeded.settings.database_dsn
    name = f"t103-{uuid4().hex}"
    config = seeded.settings.model_copy(
        update={
            "database_dsn": SecretStr(
                make_conninfo(
                    seeded.settings.database_dsn.get_secret_value(),
                    application_name=name,
                )
            )
        }
    )
    with (
        TestClient(create_app(config)) as writer,
        TestClient(create_app(seeded.settings)) as reader,
        psycopg.connect(seeded.admin, autocommit=True) as db,
        ThreadPoolExecutor(max_workers=2) as threads,
    ):
        db.execute("UPDATE moleculeflow.tenants SET max_outstanding_jobs = 1")
        created = submit(writer, seeded)
        assert created.status_code == 201
        old = created.json()
        path = created.headers["Location"]

        def cancel() -> httpx.Response:
            response: httpx.Response = writer.post(
                path + "/cancel", headers=headers(), json={"reason": "fixture"}
            )
            return response

        def wait_for_blocked(count: int) -> None:
            deadline = monotonic() + 3
            while monotonic() < deadline:
                db.execute("SELECT pg_stat_clear_snapshot()")
                waiting = db.execute(
                    """
                    SELECT count(*) FROM pg_stat_activity
                    WHERE application_name = %s
                      AND cardinality(pg_blocking_pids(pid)) > 0
                """,
                    (name,),
                ).fetchone()
                if waiting == (count,):
                    return
            pytest.fail(f"Expected {count} blocked database sessions")

        with db.transaction():
            db.execute(
                "SELECT id FROM moleculeflow.jobs WHERE id = %s FOR UPDATE",
                (old["job_id"],),
            )
            first = threads.submit(cancel)
            wait_for_blocked(1)
            second = (
                threads.submit(cancel)
                if contender == "cancel"
                else threads.submit(submit, writer, seeded, "replacement")
            )
            wait_for_blocked(2)
            assert reader.get(path, headers=headers()).json() == old
        cancelled = first.result(timeout=6)
        assert cancelled.status_code == 200
        result = second.result(timeout=6)
        if contender == "cancel":
            assert result.status_code == 200 and result.json() == cancelled.json()
        else:
            assert result.status_code == 201
        assert reader.get(path, headers=headers()).json() == cancelled.json()
        assert db.execute("""
            SELECT
                (SELECT count(*) FROM moleculeflow.jobs WHERE terminal_at IS NULL),
                (SELECT count(*) FROM moleculeflow.events WHERE type = 'JOB_CANCELLED')
        """).fetchone() == (int(contender == "submit"), 1)
        print(f"Two blocked PostgreSQL sessions for cancel vs {contender}; one event")


@pytest.mark.parametrize("state", ["SUCCEEDED", "FAILED", "RUNNING", "RETRY_WAIT"])
def test_t103_cancellation_rejects_nonqueued(seeded: Seeded, state: str) -> None:
    with (
        TestClient(create_app(seeded.settings)) as client,
        psycopg.connect(seeded.admin, autocommit=True) as db,
    ):
        created = submit(client, seeded)
        path = created.headers["Location"]
        db.execute(
            """
            UPDATE moleculeflow.jobs SET state = %s,
            terminal_at = CASE WHEN %s IN ('SUCCEEDED', 'FAILED')
                            THEN clock_timestamp() END
        """,
            (state, state),
        )
        error(
            client.post(
                path + "/cancel", headers=headers(), json={"reason": "fixture"}
            ),
            409,
            "JOB_STATE_CONFLICT",
        )
        assert db.execute("SELECT count(*) FROM moleculeflow.events").fetchone() == (1,)


def test_t103_rollback_response_loss_and_privileges(seeded: Seeded) -> None:
    assert seeded.settings.database_dsn and seeded.settings.artifact_database_dsn
    with (
        TestClient(create_app(seeded.settings)) as client,
        psycopg.connect(seeded.admin, autocommit=True) as db,
    ):
        created = submit(client, seeded)
        path = created.headers["Location"]
        job = created.json()["job_id"]
        payload = {"reason": "fixture"}
        old_expiry = db.execute(
            "SELECT expires_at FROM moleculeflow.submission_keys"
        ).fetchone()
        db.execute(
            """
            INSERT INTO moleculeflow.events (id, job_id, event_seq, type)
            VALUES (gen_random_uuid(), %s, 9223372036854775807, 'JOB_ACCEPTED')
        """,
            (job,),
        )
        error(client.post(path + "/cancel", headers=headers(), json=payload), 503)
        assert client.get(path, headers=headers()).json() == created.json()
        assert (
            db.execute("SELECT expires_at FROM moleculeflow.submission_keys").fetchone()
            == old_expiry
        )
        db.execute("DELETE FROM moleculeflow.events WHERE event_seq > 1")
        for secret in (seeded.settings.artifact_database_dsn, seeded.reconciler_dsn):
            with psycopg.connect(secret.get_secret_value(), autocommit=True) as role:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    role.execute(
                        "SELECT moleculeflow.cancel_queued_job(%s, %s)", (TENANT, job)
                    )
        with psycopg.connect(
            seeded.settings.database_dsn.get_secret_value(), autocommit=True
        ) as role:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                role.execute("UPDATE moleculeflow.jobs SET state = 'CANCELLED'")

        # Privilege drift must fence an already-running API.
        db.execute(
            "GRANT EXECUTE ON FUNCTION moleculeflow.cancel_queued_job(uuid,uuid)"
            " TO PUBLIC"
        )
        error(client.get("/readyz"), 503)
        error(client.get(path, headers=headers()), 503)
        error(client.get("/v1/jobs", headers=headers()), 503)
        error(client.post(path + "/cancel", headers=headers(), json=payload), 503)
        db.execute(
            "REVOKE EXECUTE ON FUNCTION moleculeflow.cancel_queued_job(uuid,uuid)"
            " FROM PUBLIC"
        )
        assert client.get("/readyz").status_code == 200

        index = db.execute("""
            SELECT pg_get_indexdef(indexrelid) FROM pg_index
            WHERE indexrelid = 'moleculeflow.jobs_tenant_listing'::regclass
        """).fetchone()
        assert index is not None
        db.execute("DROP INDEX moleculeflow.jobs_tenant_listing")
        error(client.get("/readyz"), 503)
        error(client.get(path, headers=headers()), 503)
        error(client.get("/v1/jobs", headers=headers()), 503)
        error(client.post(path + "/cancel", headers=headers(), json=payload), 503)
        db.execute(index[0])

        app = create_app(seeded.settings)

        async def drop_response(scope: Scope, receive: Receive, send: Send) -> None:
            async def drop(message: Message) -> None:
                if message["type"] == "http.response.start":
                    assert message["status"] == 200
                    raise ConnectionResetError(
                        "fixture discards committed cancellation"
                    )
                await send(message)

            await app(scope, receive, drop)

        with TestClient(drop_response) as dropping, pytest.raises(ConnectionResetError):
            dropping.post(path + "/cancel", headers=headers(), json=payload)
        cancelled = client.post(path + "/cancel", headers=headers(), json=payload)
        assert cancelled.status_code == 200 and cancelled.json()["state"] == "CANCELLED"
        assert db.execute("""
            SELECT count(*) FROM moleculeflow.events WHERE type = 'JOB_CANCELLED'
        """).fetchone() == (1,)


def test_t103_migration_rollback_and_rerun(
    database: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, _ = database
    apply = migrations._execute_job_queries

    def fail_after_ddl(
        conn: psycopg.Connection[tuple[object, ...]], script: str
    ) -> None:
        apply(conn, script)
        conn.execute("SELECT 1/0")

    with psycopg.connect(admin, autocommit=True) as db:
        with monkeypatch.context() as patch:
            patch.setattr(migrations, "_execute_job_queries", fail_after_ddl)
            with pytest.raises(psycopg.errors.DivisionByZero):
                migrations.migrate(db)
        assert db.execute(migrations.READ_LEDGER).fetchall() == migrations.SUPPORTED[:3]
        assert db.execute(
            "SELECT to_regprocedure('moleculeflow.cancel_queued_job(uuid,uuid)')"
        ).fetchone() == (None,)
        assert migrations.migrate(db)
        assert not migrations.migrate(db)
        assert db.execute(migrations.READ_LEDGER).fetchall() == migrations.SUPPORTED


CANCEL_ROUTINE = "moleculeflow.cancel_queued_job(uuid,uuid)"
REVIEWED_003 = "7aff7e21a9d5a29964081fb07d673cf21a6b16990efe87299452d75f8ed3f0cb"


def cancellation_snapshot(
    db: psycopg.Connection[tuple[Any, ...]], job: str
) -> tuple[Any, ...]:
    row = db.execute(
        """
        SELECT j.state, j.fence, j.terminal_at, k.expires_at,
               count(e.id), count(e.id) FILTER (WHERE e.type = 'JOB_CANCELLED')
        FROM moleculeflow.jobs AS j
        JOIN moleculeflow.submission_keys AS k ON k.job_id = j.id
        LEFT JOIN moleculeflow.events AS e ON e.job_id = j.id
        WHERE j.id = %s GROUP BY j.id, k.expires_at
    """,
        (job,),
    ).fetchone()
    assert row is not None
    return row


def test_t103_review_direct_cancellation_coordinates_migration(seeded: Seeded) -> None:
    assert seeded.settings.database_dsn is not None
    with (
        live_artifact_api(seeded.settings) as client,
        psycopg.connect(seeded.admin, autocommit=True) as owner,
        psycopg.connect(
            seeded.settings.database_dsn.get_secret_value(), autocommit=True
        ) as submission_login,
    ):
        response = submit(client, seeded)
        assert response.status_code == 201
        job = response.json()["job_id"]
        path = response.headers["Location"] + "/cancel"
        payload = {"reason": "fixture"}
        initial = cancellation_snapshot(owner, job)
        assert submission_login.execute("SELECT session_user").fetchone() == (
            "moleculeflow_submission",
        )
        submission_login.execute("SET statement_timeout = '2s'")
        with owner.transaction():
            owner.execute(
                "SELECT pg_advisory_xact_lock(%s)", (migrations.MIGRATION_LOCK,)
            )
            error(
                client.post(path, headers=headers(), json=payload),
                503,
                "STORAGE_UNAVAILABLE",
            )
            direct_result = None
            try:
                direct_result = submission_login.execute(
                    "SELECT moleculeflow.cancel_queued_job(%s, %s)", (TENANT, job)
                ).fetchone()
            except psycopg.errors.LockNotAvailable:
                pass
            unchanged = cancellation_snapshot(owner, job) == initial
            print(
                f"Direct cancellation during migration: {direct_result!r}, "
                f"lifecycle unchanged={unchanged}"
            )
            assert direct_result is None and unchanged
        final = client.post(path, headers=headers(), json=payload)
        assert final.status_code == 200 and final.json()["state"] == "CANCELLED"
        after = cancellation_snapshot(owner, job)
        assert after[:2] == ("CANCELLED", initial[1] + 1)
        assert after[3] == after[2] + timedelta(hours=24)
        assert after[4:] == (2, 1)
        assert client.post(path, headers=headers(), json=payload).json() == final.json()
        assert cancellation_snapshot(owner, job) == after


@contextmanager
def cancellation_test_roles(
    db: psycopg.Connection[tuple[Any, ...]], admin: str
) -> Iterator[tuple[sql.Identifier, sql.Identifier, str]]:
    suffix = uuid4().hex
    login_name = f"t103_login_{suffix}"
    login = sql.Identifier(login_name)
    bridge = sql.Identifier(f"t103_bridge_{suffix}")
    password = token_hex(24)
    db.execute(
        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(login, sql.Literal(password))
    )
    try:
        db.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(bridge))
        yield login, bridge, make_conninfo(admin, user=login_name, password=password)
    finally:
        db.execute(sql.SQL("DROP OWNED BY {}").format(login))
        db.execute(sql.SQL("DROP ROLE {}, {}").format(login, bridge))


@pytest.mark.parametrize(
    "drift",
    [
        "execute",
        "grant-option",
        "submission-grant-option",
        "public",
        "inherit-only",
        "set-only",
        "indirect-set",
        "set-to-inheriting-role",
    ],
)
def test_t103_review_cancellation_acl_drift(seeded: Seeded, drift: str) -> None:
    with (
        live_artifact_api(seeded.settings) as client,
        psycopg.connect(seeded.admin, autocommit=True) as db,
    ):
        assert client.get("/readyz").status_code == 200
        response = submit(client, seeded)
        assert response.status_code == 201
        job = response.json()["job_id"]
        path = response.headers["Location"]
        payload = {"reason": "fixture"}
        initial = cancellation_snapshot(db, job)
        with cancellation_test_roles(db, seeded.admin) as (login, bridge, login_dsn):
            submission_role = sql.Identifier("moleculeflow_submission")
            routine = sql.SQL(CANCEL_ROUTINE)
            grantee: sql.Composable = login
            set_target = None
            if drift in {
                "execute",
                "grant-option",
                "submission-grant-option",
                "public",
            }:
                if drift == "public":
                    grantee = sql.SQL("PUBLIC")
                elif drift == "submission-grant-option":
                    grantee = submission_role
                grant_option = (
                    sql.SQL(" WITH GRANT OPTION")
                    if drift in {"grant-option", "submission-grant-option"}
                    else sql.SQL("")
                )
                db.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}{}").format(
                        routine, grantee, grant_option
                    )
                )
                db.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA moleculeflow TO {}").format(login)
                )
            elif drift == "inherit-only":
                db.execute(
                    sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET FALSE").format(
                        submission_role, login
                    )
                )
            elif drift == "set-only":
                db.execute(
                    sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                        submission_role, login
                    )
                )
                set_target = submission_role
            else:
                db.execute(
                    sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                        bridge, login
                    )
                )
                if drift == "indirect-set":
                    db.execute(
                        sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                            submission_role, bridge
                        )
                    )
                    set_target = submission_role
                else:
                    db.execute(
                        sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET FALSE").format(
                            submission_role, bridge
                        )
                    )
                    set_target = bridge
            try:
                privilege = (
                    "SELECT has_function_privilege(current_user, p.oid, %s)"
                    " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                    " WHERE n.nspname = 'moleculeflow'"
                    " AND p.proname = 'cancel_queued_job'"
                )
                if drift == "submission-grant-option":
                    assert seeded.settings.database_dsn is not None
                    login_dsn = seeded.settings.database_dsn.get_secret_value()
                with psycopg.connect(login_dsn) as principal:
                    if set_target is not None:
                        assert principal.execute(
                            privilege, ("EXECUTE",)
                        ).fetchone() == (False,)
                        principal.execute(sql.SQL("SET ROLE {}").format(set_target))
                    permission = (
                        "EXECUTE WITH GRANT OPTION"
                        if drift in {"grant-option", "submission-grant-option"}
                        else "EXECUTE"
                    )
                    assert principal.execute(privilege, (permission,)).fetchone() == (
                        True,
                    )
                readiness = client.get("/readyz")
                print(
                    f"ACL fixture {drift}: login authority confirmed, "
                    f"readiness={readiness.status_code}"
                )
                error(readiness, 503, "STORAGE_UNAVAILABLE")
                error(client.get(path, headers=headers()), 503, "STORAGE_UNAVAILABLE")
                error(
                    client.get("/v1/jobs", headers=headers()),
                    503,
                    "STORAGE_UNAVAILABLE",
                )
                error(
                    client.post(path + "/cancel", headers=headers(), json=payload),
                    503,
                    "STORAGE_UNAVAILABLE",
                )
                assert cancellation_snapshot(db, job) == initial
                with pytest.raises(migrations.MigrationError, match="privileges"):
                    migrations.migrate(db)
            finally:
                if drift == "public":
                    db.execute(
                        sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM PUBLIC").format(
                            routine
                        )
                    )
                if drift == "submission-grant-option":
                    db.execute(
                        sql.SQL(
                            "REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION {} FROM {}"
                        ).format(routine, submission_role)
                    )
        assert not migrations.migrate(db)
        assert client.get("/readyz").status_code == 200
        assert (
            client.post(path + "/cancel", headers=headers(), json=payload).status_code
            == 200
        )
        assert cancellation_snapshot(db, job)[4:] == (2, 1)


def test_t103_review_default_acl_blocks_migration(database: tuple[str, str]) -> None:
    admin, name = database
    reader = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_READER_DSN"], dbname=name, port=compose_port()
    )
    with psycopg.connect(admin, autocommit=True) as db:
        with db.transaction():
            db.execute("SET LOCAL search_path = pg_catalog")
            for path, (version, digest) in zip(
                (
                    migrations.BOOTSTRAP_PATH,
                    migrations.LIFECYCLE_PATH,
                    migrations.INPUT_UPLOADS_PATH,
                ),
                migrations.SUPPORTED[:3],
                strict=True,
            ):
                db.execute(path.read_text())
                db.execute(
                    "INSERT INTO moleculeflow_meta.schema_migrations"
                    " (version, checksum_sha256) VALUES (%s,%s)",
                    (version, digest),
                )
        with cancellation_test_roles(db, admin) as (login, _, _):
            default_grant = sql.SQL(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA moleculeflow"
                " GRANT EXECUTE ON FUNCTIONS TO {}"
            ).format(login)
            db.execute(default_grant)
            rejected = False
            try:
                migrations.migrate(db)
            except migrations.MigrationError as failure:
                assert "privileges" in str(failure)
                rejected = True
            print(f"Default EXECUTE fixture: migration rejected={rejected}")
            assert rejected
            assert (
                db.execute(migrations.READ_LEDGER).fetchall()
                == migrations.SUPPORTED[:3]
            )
            assert db.execute(
                "SELECT to_regprocedure(%s), to_regclass(%s)",
                (CANCEL_ROUTINE, "moleculeflow.jobs_tenant_state_listing"),
            ).fetchone() == (None, None)
            assert db.execute("SELECT count(*) FROM pg_default_acl").fetchone() == (1,)
        with live_artifact_api(Settings(database_dsn=SecretStr(reader))) as client:
            error(client.get("/readyz"), 503, "STORAGE_UNAVAILABLE")
            assert migrations.migrate(db)
            assert not migrations.migrate(db)
            assert client.get("/readyz").status_code == 200


def test_t103_review_rejects_obsolete_003(seeded: Seeded) -> None:
    with (
        live_artifact_api(seeded.settings) as client,
        psycopg.connect(seeded.admin, autocommit=True) as db,
    ):
        db.execute(
            "UPDATE moleculeflow_meta.schema_migrations"
            " SET checksum_sha256 = %s WHERE version = 3",
            (REVIEWED_003,),
        )
        with pytest.raises(migrations.MigrationError, match="checksum mismatch"):
            migrations.migrate(db)
        error(client.get("/readyz"), 503, "STORAGE_UNAVAILABLE")


def upload_headers(
    key: str = "upload", token: str = TOKEN, media: str = "application/octet-stream"
) -> dict[str, str]:
    return headers(key, token) | {
        "Content-Type": "Application/Octet-Stream",
        "X-Artifact-Media-Type": media,
    }


def test_t102_requires_authentication() -> None:
    with TestClient(create_app(Settings())) as client:
        error(client.post("/v1/artifacts", content=b"opaque"), 401)


def receive_chunks(app: FastAPI, chunks: Iterator[bytes]) -> ASGIApp:
    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        async def next_chunk() -> Message:
            chunk = next(chunks, None)
            return {
                "type": "http.request",
                "body": chunk or b"",
                "more_body": chunk is not None,
            }

        await app(scope, next_chunk if scope["type"] == "http" else receive, send)

    return wrapped


@pytest.mark.parametrize("content", [b"", b"\xff\x00opaque", b"PK\x03"])
def test_t102_upload_download_and_replay(seeded: Seeded, content: bytes) -> None:
    with TestClient(create_app(seeded.settings)) as client:
        first = client.post(
            "/v1/artifacts",
            headers=upload_headers()
            | {"X-Content-SHA256": sha256(content).hexdigest()},
            content=content,
        )
        assert first.status_code == 201, first.text
        artifact = first.json()
        check_schema("Artifact", artifact)
        assert artifact["sha256"] == sha256(content).hexdigest()
        assert artifact["size_bytes"] == len(content)
        assert artifact["media_type"] == "application/octet-stream"
        key = UUID(artifact["artifact_id"]).hex
        assert (seeded.root / key).stat().st_mode & 0o777 == 0o400
        assert not (seeded.root / local.temporary_name(key)).exists()
        path = f"/v1/artifacts/{artifact['artifact_id']}/content"
        fetched = client.get(path, headers=headers())
        assert fetched.status_code == 200
        assert fetched.content == content
        assert fetched.headers["X-Content-SHA256"] == artifact["sha256"]
        error(client.get(path, headers=headers(token=OTHER_TOKEN)), 404)
        replay = client.post(
            "/v1/artifacts",
            headers=upload_headers(media="APPLICATION/OCTET-STREAM"),
            content=content,
        )
        assert replay.status_code == 200
        assert replay.json() == artifact
        error(
            client.post(
                "/v1/artifacts",
                headers=upload_headers(media="application/json"),
                content=content,
            ),
            409,
            "IDEMPOTENCY_CONFLICT",
        )
        error(
            client.post(
                "/v1/artifacts", headers=upload_headers(), content=content + b"x"
            ),
            409,
            "IDEMPOTENCY_CONFLICT",
        )
        error(
            client.post(
                "/v1/artifacts",
                headers=upload_headers() | {"X-Content-SHA256": "0" * 64},
                content=content,
            ),
            422,
        )


@pytest.mark.parametrize(
    "signature",
    [
        bytes.fromhex(value)
        for value in (
            "504b0304",
            "504b0506",
            "504b0708",
            "504b3030",
            "1f8b",
            "425a68",
            "fd377a585a00",
            "377abcaf271c",
            "526172211a0700",
            "526172211a070100",
        )
    ]
    + [b"x" * 257 + b"ustar\0", b"x" * 257 + b"ustar ", bytes(1024)],
)
def test_t102_rejects_split_archive_signature(seeded: Seeded, signature: bytes) -> None:
    chunks = (signature[index : index + 1] for index in range(len(signature)))
    with TestClient(receive_chunks(create_app(seeded.settings), chunks)) as client:
        error(
            client.post("/v1/artifacts", headers=upload_headers()),
            422,
        )


def test_t102_headers_and_actual_stream_bounds(seeded: Seeded) -> None:
    settings = seeded.settings.model_copy(update={"max_input_bytes": 16})
    valid = upload_headers()
    without_media = {k: v for k, v in valid.items() if k != "X-Artifact-Media-Type"}
    with TestClient(create_app(settings)) as client:
        for invalid in (
            without_media,
            upload_headers(media="application/json"),
            upload_headers(media="application/octet-stream;x=1"),
            valid | {"Content-Type": "text/plain"},
        ):
            error(client.post("/v1/artifacts", headers=invalid, content=b"x"), 415)
        duplicate = [
            *valid.items(),
            ("X-Artifact-Media-Type", "application/octet-stream"),
        ]
        error(client.post("/v1/artifacts", headers=duplicate, content=b"x"), 415)
        error(
            client.post(
                "/v1/artifacts",
                headers=valid | {"X-Content-SHA256": "too-short"},
                content=b"x",
            ),
            400,
        )
        with psycopg.connect(seeded.admin) as conn:
            assert conn.execute(
                "SELECT count(*) FROM moleculeflow.input_uploads"
            ).fetchone() == (0,)
        response = client.post(
            "/v1/artifacts",
            headers=upload_headers("boundary"),
            content=iter([b"a" * 8, b"b" * 8]),
        )
        assert response.status_code == 201
        assert response.json()["size_bytes"] == 16
    receiver = receive_chunks(create_app(settings), iter([b"a" * 8, b"b" * 9]))
    with TestClient(receiver) as client:
        error(
            client.post(
                "/v1/artifacts",
                headers=upload_headers("wrong-length") | {"Content-Length": "1"},
            ),
            413,
        )
    with api_process(settings) as client:
        request = client.build_request(
            "POST",
            "/v1/artifacts",
            headers=upload_headers("chunked"),
            content=iter([b"a" * 8, b"b" * 9]),
        )
        assert "Content-Length" not in request.headers
        error(client.send(request), 413)


def test_t102_default_stream_uses_bounded_memory(seeded: Seeded) -> None:
    limit = seeded.settings.max_input_bytes
    chunk = bytes([255]) * seeded.settings.artifact_chunk_bytes
    assert limit == 64 << 20
    assert seeded.settings.global_artifact_bytes == 4 << 30
    assert seeded.settings.tenant_artifact_bytes == 512 << 20
    assert len(chunk) == 128 << 10
    with api_process(seeded.settings, max_growth_kib=16 << 10) as client:
        response = client.post(
            "/v1/artifacts",
            headers=upload_headers(),
            content=(chunk for _ in range(limit // len(chunk))),
            timeout=15,
        )
        assert response.status_code == 201, response.text
        assert response.json()["size_bytes"] == limit
        actual = sha256()
        downloaded = 0
        with client.stream(
            "GET",
            f"/v1/artifacts/{response.json()['artifact_id']}/content",
            headers=headers(),
            timeout=15,
        ) as download:
            assert download.status_code == 200
            for block in download.iter_bytes(chunk_size=len(chunk)):
                actual.update(block)
                downloaded += len(block)
        assert downloaded == limit
        assert actual.hexdigest() == response.json()["sha256"]
        print(f"streamed upload and download bytes={limit}")


@pytest.mark.parametrize("capacity_mib", [63, 96])
def test_t102_disk_headroom_covers_reserved_writes(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch, capacity_mib: int
) -> None:
    def free_space(_: int) -> SimpleNamespace:
        return SimpleNamespace(
            f_bavail=local.DISK_HEADROOM + (capacity_mib << 20), f_frsize=1
        )

    monkeypatch.setattr(os, "fstatvfs", free_space)
    with TestClient(create_app(seeded.settings)) as client:
        uploaded = client.post("/v1/artifacts", headers=upload_headers(), content=b"x")
        if capacity_mib == 63:
            error(uploaded, 503)
            assert set(seeded.root.iterdir()) == {seeded.root / INPUT.hex}
            with psycopg.connect(seeded.admin) as conn:
                receipt = conn.execute(
                    "SELECT artifact_id, abandoned_at IS NOT NULL, reclaimed_at,"
                    " staging_started_at FROM moleculeflow.input_uploads"
                ).fetchone()
                assert receipt is not None and receipt[1:] == (True, None, None)
            capacity_mib = 96
            fresh = client.post(
                "/v1/artifacts", headers=upload_headers("fresh"), content=b"x"
            )
            assert fresh.status_code == 201, fresh.text
            retry = client.post("/v1/artifacts", headers=upload_headers(), content=b"x")
            assert retry.status_code == 201, retry.text
            assert UUID(retry.json()["artifact_id"]) != receipt[0]
        else:
            assert uploaded.status_code == 201, uploaded.text


def test_t102_abandonment_database_failure_keeps_reservation(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    def insufficient_space(*_: object) -> None:
        raise OSError("test unavailable headroom")

    async def lost_database(*_: object) -> None:
        raise psycopg.OperationalError("test unavailable database")

    monkeypatch.setattr(local, "require_headroom", insufficient_space)
    monkeypatch.setattr(artifacts, "abandon", lost_database)
    with TestClient(create_app(seeded.settings)) as client:
        error(client.post("/v1/artifacts", headers=upload_headers(), content=b"x"), 503)
    with psycopg.connect(seeded.admin) as conn:
        assert conn.execute(
            "SELECT a.state, a.size_bytes, u.abandoned_at, u.staging_started_at"
            " FROM moleculeflow.artifacts a JOIN moleculeflow.input_uploads u"
            " ON a.id = u.artifact_id"
        ).fetchone() == ("RESERVED", 64 << 20, None, None)
    assert set(seeded.root.iterdir()) == {seeded.root / INPUT.hex}


@pytest.mark.parametrize("at_byte_limit", [True, False])
def test_t102_two_processes_reserve_and_replay_at_quota(
    seeded: Seeded, at_byte_limit: bool
) -> None:
    settings = seeded.settings.model_copy(
        update={
            "max_input_bytes": 16,
            "tenant_upload_reservations": 1,
            "global_upload_reservations": 1,
            "global_artifact_bytes": len(PAYLOAD) + (16 if at_byte_limit else 40),
        }
    )
    started, release = Event(), Event()

    def body() -> Iterator[bytes]:
        yield b"a"
        started.set()
        assert release.wait(8)
        yield b"b"

    with (
        api_process(settings) as first_api,
        api_process(settings) as second_api,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        writer = executor.submit(
            first_api.post, "/v1/artifacts", headers=upload_headers(), content=body()
        )
        try:
            assert started.wait(5)
            with psycopg.connect(seeded.admin, autocommit=True) as conn:
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    state = conn.execute(
                        "SELECT state, size_bytes FROM moleculeflow.artifacts"
                        " WHERE state = 'RESERVED'"
                    ).fetchall()
                    if state == [("RESERVED", 16)]:
                        break
                    Event().wait(0.02)
                else:
                    pytest.fail("first process never committed its reservation")
                receipt_query = (
                    "SELECT artifact_id, writer_deadline, superseded_at, tombstoned_at,"
                    " reclaimed_at FROM moleculeflow.input_uploads ORDER BY artifact_id"
                )
                before = conn.execute(receipt_query).fetchall()
            files = set(seeded.root.iterdir())
            for key, media, status in (
                ("upload", "application/json", 409),
                ("upload", "malformed", 415),
                ("new-media", "application/json", 415),
            ):
                error(
                    second_api.post(
                        "/v1/artifacts",
                        headers=upload_headers(key, media=media),
                        content=b"ab",
                    ),
                    status,
                )
            with psycopg.connect(seeded.admin) as conn:
                assert conn.execute(receipt_query).fetchall() == before
            # The original writer can create its stage, but rejected keys have no path.
            assert set(seeded.root.iterdir()) - files <= {
                seeded.root / local.temporary_name(before[0][0].hex)
            }
            error(
                second_api.post(
                    "/v1/artifacts", headers=upload_headers(), content=b"ab"
                ),
                409,
            )
            error(
                second_api.post(
                    "/v1/artifacts", headers=upload_headers("second"), content=b"ab"
                ),
                429,
            )
            error(
                second_api.post(
                    "/v1/artifacts",
                    headers=upload_headers(token=OTHER_TOKEN),
                    content=b"ab",
                ),
                503,
            )
            with psycopg.connect(seeded.admin) as conn:
                assert conn.execute(
                    "SELECT state, size_bytes FROM moleculeflow.artifacts"
                    " WHERE state = 'RESERVED'"
                ).fetchall() == [("RESERVED", 16)]
        finally:
            release.set()
        first = writer.result(8)
        assert first.status_code == 201, first.text
        with psycopg.connect(seeded.admin) as conn:
            assert conn.execute(
                "SELECT state, size_bytes FROM moleculeflow.artifacts WHERE id = %s",
                (first.json()["artifact_id"],),
            ).fetchone() == ("VERIFIED", 2)
        other = second_api.post(
            "/v1/artifacts",
            headers=upload_headers(token=OTHER_TOKEN),
            content=b"third",
        )
        if at_byte_limit:
            error(other, 503)
        else:
            assert other.status_code == 201
        replay = second_api.post(
            "/v1/artifacts", headers=upload_headers(), content=b"ab"
        )
        assert replay.status_code == 200 and replay.json() == first.json()


def reconcile_seeded(seeded: Seeded) -> tuple[int, int]:
    dsn = seeded.reconciler_dsn

    async def run() -> tuple[int, int]:
        async with database_pool(dsn) as pool:
            return await reconcile(pool, seeded.root)

    return asyncio.run(run())


def test_t102_reconciler_launch_requires_separate_dsn(seeded: Seeded) -> None:
    command = [sys.executable, "-m", "src.moleculeflow.artifacts.reconcile"]
    environment = {
        name: os.environ[name]
        for name in ("HOME", "PATH", "PGPASSFILE")
        if name in os.environ
    }
    environment["MOLECULEFLOW_ARTIFACT_ROOT"] = str(seeded.root)
    api_dsn = seeded.settings.artifact_database_dsn
    assert api_dsn is not None
    without = subprocess.run(
        command,
        env=environment
        | {
            "MOLECULEFLOW_ARTIFACT_DATABASE_DSN": api_dsn.get_secret_value(),
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert without.returncode == 1 and "Configure the reconciler" in without.stdout
    cleanup_dsn = seeded.reconciler_dsn.get_secret_value()
    with_dsn = subprocess.run(
        command,
        env=environment
        | {
            "MOLECULEFLOW_RECONCILER_DATABASE_DSN": cleanup_dsn,
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert with_dsn.returncode == 0 and "tombstoned=0 reclaimed=0" in with_dsn.stdout


def test_t102_live_media_policy_for_expired_and_completed_keys(seeded: Seeded) -> None:
    dsn = seeded.settings.artifact_database_dsn
    assert dsn is not None
    with psycopg.connect(dsn.get_secret_value()) as conn:
        assert conn.execute(
            "SELECT moleculeflow.reserve_input(%s,%s,%s,%s,%s::bigint[])",
            (
                TENANT,
                uuid4(),
                uuid4(),
                "expired",
                artifacts.admission_policy(seeded.settings),
            ),
        ).fetchone() == (201,)
    age_upload(seeded, "expired", past_grace=False)
    with (
        api_process(seeded.settings) as client,
        psycopg.connect(seeded.admin, autocommit=True) as conn,
    ):
        first = client.post("/v1/artifacts", headers=upload_headers(), content=b"x")
        assert first.status_code == 201
        before = conn.execute(
            "SELECT * FROM moleculeflow.input_uploads ORDER BY key"
        ).fetchall()
        paths = set(seeded.root.iterdir())
        for key, status in (("expired", 415), ("upload", 409)):
            error(
                client.post(
                    "/v1/artifacts",
                    headers=upload_headers(key, media="application/json"),
                    content=b"x",
                ),
                status,
            )
        replay = client.post("/v1/artifacts", headers=upload_headers(), content=b"x")
        assert replay.status_code == 200 and replay.json() == first.json()
        assert (
            conn.execute(
                "SELECT * FROM moleculeflow.input_uploads ORDER BY key"
            ).fetchall()
            == before
        )
        assert set(seeded.root.iterdir()) == paths


@pytest.mark.parametrize("fault", ["unlink", "fsync", "database"])
def test_t102_only_reconciler_releases_physical_orphan_charge(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    api_dsn = seeded.settings.artifact_database_dsn
    assert api_dsn is not None
    identity, writer = uuid4(), uuid4()
    reserve = "SELECT moleculeflow.reserve_input(%s,%s,%s,%s,%s::bigint[])"
    transition = "SELECT moleculeflow.transition_input(%s,%s,%s,%s)"
    cleanup = "SELECT moleculeflow.reconcile_input(%s,%s,%s)"
    args = (
        TENANT,
        identity,
        writer,
        "orphan",
        artifacts.admission_policy(seeded.settings),
    )
    with psycopg.connect(api_dsn.get_secret_value(), autocommit=True) as api:
        assert api.execute(reserve, args).fetchone() == (201,)
        assert api.execute(
            transition, (TENANT, identity, "stage", writer)
        ).fetchone() == (True,)
        orphan = seeded.root / local.temporary_name(identity.hex)
        orphan.write_bytes(b"staged fixture")
        age_upload(seeded, "orphan", past_grace=True)
        with psycopg.connect(
            seeded.reconciler_dsn.get_secret_value(), autocommit=True
        ) as worker:
            assert worker.execute(cleanup, (TENANT, identity, "expire")).fetchone() == (
                True,
            )
            for query, values in (
                (reserve, args),
                (transition, (TENANT, identity, "finalize", writer)),
                (
                    "UPDATE moleculeflow.artifacts SET sha256 = sha256 WHERE id = %s",
                    (INPUT,),
                ),
                ("INSERT INTO moleculeflow.jobs DEFAULT VALUES", ()),
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    worker.execute(query, values)
            assert worker.execute(cleanup, (TENANT, INPUT, "reclaim")).fetchone() == (
                False,
            )
        before = api.execute(
            "SELECT tombstoned_at, reclaimed_at FROM moleculeflow.input_uploads"
            " WHERE artifact_id = %s",
            (identity,),
        ).fetchone()
        assert before is not None and before[0] is not None and before[1] is None
        assert api.execute(
            transition, (TENANT, identity, "reclaim", writer)
        ).fetchone() == (False,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            api.execute(cleanup, (TENANT, identity, "reclaim"))
        assert orphan.read_bytes() == b"staged fixture"

    fsync, reclaimed = os.fsync, artifacts.reclaimed
    synced = Event()

    def sync_directory(fd: int) -> None:
        assert not orphan.exists()
        fsync(fd)
        synced.set()

    async def confirm(pool: submission.Pool, tenant: UUID, target: UUID) -> bool:
        assert synced.is_set() and not orphan.exists()
        return await reclaimed(pool, tenant, target)

    def fail(*_: object, **__: object) -> None:
        raise OSError("injected cleanup I/O failure")

    async def db_fail(*_: object) -> bool:
        assert synced.is_set() and not orphan.exists()
        raise psycopg.OperationalError("injected confirmation failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", sync_directory)
        if fault == "unlink":
            patch.setattr(os, "unlink", fail)
        elif fault == "fsync":
            patch.setattr(os, "fsync", fail)
        else:
            patch.setattr(artifacts, "reclaimed", db_fail)
        with pytest.raises((OSError, psycopg.OperationalError)):
            reconcile_seeded(seeded)
    with psycopg.connect(seeded.admin) as conn:
        assert conn.execute("""
            SELECT p.prosecdef, p.proconfig, p.proowner = n.nspowner,
                NOT EXISTS (SELECT 1 FROM aclexplode(p.proacl) WHERE grantee = 0)
            FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'moleculeflow' AND p.proname = 'reconcile_input'
            """).fetchone() == (True, ["search_path=pg_catalog"], True, True)
        assert conn.execute(
            "SELECT u.tombstoned_at, u.reclaimed_at, a.size_bytes"
            " FROM moleculeflow.input_uploads u JOIN moleculeflow.artifacts a"
            " ON a.id = u.artifact_id WHERE a.id = %s",
            (identity,),
        ).fetchone() == (*before, 64 << 20)
    assert orphan.exists() == (fault == "unlink")
    with monkeypatch.context() as patch:
        synced.clear()
        patch.setattr(os, "fsync", sync_directory)
        patch.setattr(artifacts, "reclaimed", confirm)
        assert reconcile_seeded(seeded) == (0, 1)
        assert reconcile_seeded(seeded) == (0, 0)
    assert not orphan.exists() and (seeded.root / INPUT.hex).exists()


def age_upload(seeded: Seeded, key: str, *, past_grace: bool) -> str:
    elapsed = "25 hours" if past_grace else "1 minute"
    with psycopg.connect(seeded.admin) as conn:
        row = conn.execute(
            "UPDATE moleculeflow.input_uploads"
            " SET writer_deadline = statement_timestamp() - %s::interval,"
            " reclaim_after = statement_timestamp() - %s::interval"
            " + interval '24 hours'"
            " WHERE key = %s RETURNING artifact_id",
            (elapsed, elapsed, key),
        ).fetchone()
        assert row is not None
        return str(row[0]).replace("-", "")


@pytest.mark.parametrize("after_publish", [False, True])
def test_t102_failed_registration_or_publication_is_reclaimed(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch, after_publish: bool
) -> None:
    def fail_publish(*args: object) -> None:
        raise OSError("test interruption during publication")

    with TestClient(create_app(seeded.settings)) as client:
        with monkeypatch.context() as patch, psycopg.connect(seeded.admin) as blocker:
            if after_publish:
                publish = local.publish

                def block_registration(
                    root: int, fd: int, key: str, deadline: float
                ) -> None:
                    publish(root, fd, key, deadline)
                    blocker.execute(
                        "SELECT id FROM moleculeflow.artifacts"
                        " WHERE id = %s FOR UPDATE",
                        (UUID(hex=key),),
                    )

                patch.setattr(local, "publish", block_registration)
            else:
                patch.setattr(local, "publish", fail_publish)
            error(
                client.post("/v1/artifacts", headers=upload_headers(), content=b"x"),
                503,
            )
        key = age_upload(seeded, "upload", past_grace=False)
        assert (seeded.root / key).exists() is after_publish
        assert (seeded.root / local.temporary_name(key)).exists() is not after_publish
        assert reconcile_seeded(seeded) == (1, 0)
        with psycopg.connect(seeded.admin, autocommit=True) as conn:
            conn.execute(
                "UPDATE moleculeflow.tenants SET max_artifact_bytes = %s WHERE id = %s",
                (len(PAYLOAD) + (64 << 20), TENANT),
            )
            error(
                client.post(
                    "/v1/artifacts", headers=upload_headers("new-key"), content=b"x"
                ),
                429,
            )
            conn.execute(
                "UPDATE moleculeflow.tenants"
                " SET max_artifact_bytes = DEFAULT WHERE id = %s",
                (TENANT,),
            )
        error(
            client.get(f"/v1/artifacts/{UUID(hex=key)}/content", headers=headers()), 404
        )
        retry = client.post("/v1/artifacts", headers=upload_headers(), content=b"x")
        assert retry.status_code == 201
        assert retry.json()["artifact_id"] != str(UUID(hex=key))
        with psycopg.connect(seeded.admin) as conn:
            conn.execute(
                "UPDATE moleculeflow.input_uploads"
                " SET writer_deadline = statement_timestamp() - interval '25 hours',"
                " reclaim_after = statement_timestamp() - interval '1 hour'"
                " WHERE artifact_id = %s",
                (UUID(hex=key),),
            )
            assert conn.execute(
                "SELECT state, size_bytes FROM moleculeflow.artifacts WHERE id = %s",
                (UUID(hex=key),),
            ).fetchone() == ("TOMBSTONED", 64 << 20)
        assert reconcile_seeded(seeded) == (0, 1)
        assert reconcile_seeded(seeded) == (0, 0)
        assert not (seeded.root / key).exists()
        assert not (seeded.root / local.temporary_name(key)).exists()
        assert (seeded.root / INPUT.hex).exists()


def test_t102_tombstone_fences_a_late_publication(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release = Event(), Event()
    publish = local.publish

    def pause(directory: int, fd: int, key: str, deadline: float) -> None:
        entered.set()
        assert release.wait(10)
        publish(directory, fd, key, deadline)

    monkeypatch.setattr(local, "publish", pause)
    with (
        TestClient(create_app(seeded.settings)) as client,
        ThreadPoolExecutor(1) as executor,
    ):
        writer = executor.submit(
            client.post, "/v1/artifacts", headers=upload_headers(), content=b"late"
        )
        try:
            assert entered.wait(5)
            key = age_upload(seeded, "upload", past_grace=True)
            assert reconcile_seeded(seeded) == (1, 0)
            assert (seeded.root / local.temporary_name(key)).is_file()
        finally:
            release.set()
        error(writer.result(10), 409)
        assert (seeded.root / key).is_file()
        assert reconcile_seeded(seeded) == (0, 1)
        assert not (seeded.root / key).exists()


@pytest.mark.parametrize("damage", ["missing", "wrong-size", "wrong-digest", "symlink"])
def test_t102_integrity_failures_never_send_success(
    seeded: Seeded, damage: str
) -> None:
    stored = seeded.root / INPUT.hex
    if damage == "missing":
        stored.unlink()
    elif damage == "symlink":
        stored.unlink()
        other = seeded.root.parent / "outside-input"
        other.write_bytes(PAYLOAD)
        stored.symlink_to(other)
    else:
        stored.write_bytes(b"x" * (len(PAYLOAD) + (damage == "wrong-size")))
    with TestClient(create_app(seeded.settings)) as client:
        error(
            client.get(f"/v1/artifacts/{INPUT}/content", headers=headers()),
            503,
            "INTEGRITY_FAILURE",
        )


@pytest.mark.parametrize("disconnect", [True, False])
def test_t102_incomplete_stream_stays_unverified(
    seeded: Seeded, disconnect: bool
) -> None:
    settings = seeded.settings.model_copy(update={"artifact_timeout_seconds": 1})
    app = create_app(settings)

    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        sent = False

        async def interrupted() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": b"partial", "more_body": True}
            if not disconnect:
                await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        await app(scope, interrupted if scope["type"] == "http" else receive, send)

    with TestClient(wrapped) as client:
        error(
            client.post("/v1/artifacts", headers=upload_headers()),
            400 if disconnect else 503,
        )
    with psycopg.connect(seeded.admin) as conn:
        assert conn.execute(
            "SELECT state, size_bytes FROM moleculeflow.artifacts"
            " WHERE state <> 'VERIFIED'"
        ).fetchall() == [("RESERVED", 64 << 20)]


def test_t102_root_and_publication_reject_unsafe_names(seeded: Seeded) -> None:
    alias = seeded.root.parent / "symlink-root"
    alias.symlink_to(seeded.root, target_is_directory=True)
    with pytest.raises(OSError), local.directory(alias):
        pytest.fail("opened a symlinked artifact root")
    artifact_key = uuid4().hex
    final = seeded.root / artifact_key
    final.write_bytes(b"original")
    with (
        local.directory(seeded.root, exclusive=False) as directory,
        local.stage(directory, artifact_key) as fd,
    ):
        with pytest.raises(OSError):
            local.open_input(directory, "../outside-input")
        with pytest.raises(FileExistsError):
            local.publish(directory, fd, artifact_key, monotonic() + 5)
    assert final.read_bytes() == b"original"


def test_t102_download_streams_the_verified_descriptor(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    verify = local.verify
    stored = seeded.root / INPUT.hex

    def replace_name(
        fd: int, size: int, digest: str, chunk: int, deadline: float
    ) -> None:
        verify(fd, size, digest, chunk, deadline)
        stored.rename(seeded.root / "original-inode")
        stored.write_bytes(b"replacement")

    monkeypatch.setattr(local, "verify", replace_name)
    with TestClient(create_app(seeded.settings)) as client:
        result = client.get(f"/v1/artifacts/{INPUT}/content", headers=headers())
        assert result.status_code == 200
        assert result.content == PAYLOAD
        assert result.headers["X-Content-SHA256"] == sha256(PAYLOAD).hexdigest()


def test_t102_writer_and_submission_roles_are_isolated(seeded: Seeded) -> None:
    artifact_dsn = seeded.settings.artifact_database_dsn
    submission_dsn = seeded.settings.database_dsn
    assert artifact_dsn and submission_dsn
    with psycopg.connect(artifact_dsn.get_secret_value(), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "UPDATE moleculeflow.artifacts SET sha256 = sha256 WHERE FALSE"
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE moleculeflow.input_uploads SET key = key WHERE FALSE")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT id FROM moleculeflow.jobs")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM moleculeflow.artifacts WHERE FALSE")
    with psycopg.connect(submission_dsn.get_secret_value(), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT key FROM moleculeflow.input_uploads")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "UPDATE moleculeflow.artifacts SET state = 'VERIFIED' WHERE FALSE"
            )


def test_t102_running_app_rejects_schema_drift(seeded: Seeded) -> None:
    with (
        TestClient(create_app(seeded.settings)) as client,
        psycopg.connect(seeded.admin, autocommit=True) as conn,
    ):
        assert client.get("/readyz").status_code == 200
        index = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'moleculeflow'"
            " AND indexname = 'input_uploads_expiry'"
        ).fetchone()
        assert index is not None
        conn.execute("DROP INDEX moleculeflow.input_uploads_expiry")
        error(client.get("/readyz"), 503)
        error(client.post("/v1/artifacts", headers=upload_headers(), content=b"x"), 503)
        error(submit(client, seeded), 503)
        assert set(seeded.root.iterdir()) == {seeded.root / INPUT.hex}
        assert conn.execute(
            "SELECT count(*) FROM moleculeflow.input_uploads"
        ).fetchone() == (0,)
        conn.execute(index[0])
        assert (
            client.post(
                "/v1/artifacts", headers=upload_headers(), content=b"x"
            ).status_code
            == 201
        )


def test_t102_schema_drift_fences_finalization_and_reclamation(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = local.publish
    with psycopg.connect(seeded.admin, autocommit=True) as conn:
        index = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'moleculeflow'"
            " AND indexname = 'input_uploads_expiry'"
        ).fetchone()
        assert index is not None

        def break_schema(root: int, fd: int, key: str, deadline: float) -> None:
            publish(root, fd, key, deadline)
            conn.execute("DROP INDEX moleculeflow.input_uploads_expiry")

        with (
            TestClient(create_app(seeded.settings)) as client,
            monkeypatch.context() as patch,
        ):
            patch.setattr(local, "publish", break_schema)
            error(
                client.post("/v1/artifacts", headers=upload_headers(), content=b"x"),
                503,
            )
            key = age_upload(seeded, "upload", past_grace=True)
            assert (seeded.root / key).exists()
            with pytest.raises(migrations.MigrationError, match="schema mismatch"):
                reconcile_seeded(seeded)
            assert (seeded.root / key).exists()
            assert conn.execute(
                "SELECT state FROM moleculeflow.artifacts WHERE id = %s",
                (UUID(hex=key),),
            ).fetchone() == ("RESERVED",)
            conn.execute(index[0])
        assert reconcile_seeded(seeded) == (1, 1)
        assert not (seeded.root / key).exists()


def test_t102_transition_credentials_enforce_writer_and_state(seeded: Seeded) -> None:
    dsn = seeded.settings.artifact_database_dsn
    assert dsn is not None
    with psycopg.connect(dsn.get_secret_value(), autocommit=True) as conn:
        for assignment in (
            "sha256 = sha256",
            "size_bytes = size_bytes",
            "state = state",
            "media_type = media_type",
            "tenant_id = tenant_id",
            "storage_key = storage_key",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    sql.SQL(
                        "UPDATE moleculeflow.artifacts SET {} WHERE id = %s"
                    ).format(sql.SQL(assignment)),
                    (INPUT,),
                )
        for purpose, state in (
            ("INPUT", "VERIFIED"),
            ("CANDIDATE", "RESERVED"),
            ("PUBLISHED", "VERIFIED"),
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    """
                    INSERT INTO moleculeflow.artifacts
                        (id, tenant_id, purpose, sha256, size_bytes, media_type,
                         storage_key, state, verified_at)
                    VALUES (%s, %s, %s, %s, 1, 'application/octet-stream', %s,
                        %s, clock_timestamp())
                    """,
                    (uuid4(), TENANT, purpose, "a" * 64, uuid4().hex, state),
                )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT writer_token FROM moleculeflow.input_uploads")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "UPDATE moleculeflow.input_admission_policy SET limits = limits"
            )
        for key in ("verified", "expired"):
            identity, writer = uuid4(), uuid4()
            assert conn.execute(
                "SELECT moleculeflow.reserve_input(%s, %s, %s, %s, %s::bigint[])",
                (
                    TENANT,
                    identity,
                    writer,
                    key,
                    artifacts.admission_policy(seeded.settings),
                ),
            ).fetchone() == (201,)
            change = "SELECT moleculeflow.transition_input(%s,%s,%s,%s,%s,%s)"
            assert conn.execute(
                change, (TENANT, identity, "stage", uuid4(), None, None)
            ).fetchone() == (False,)
            assert conn.execute(
                change, (TENANT, identity, "stage", writer, None, None)
            ).fetchone() == (True,)
            assert conn.execute(
                change, (TENANT, identity, "abandon", writer, None, None)
            ).fetchone() == (False,)
            assert conn.execute(
                change, (TENANT, identity, "reclaim", None, None, None)
            ).fetchone() == (False,)
            finalize = (TENANT, identity, "finalize", writer, 1, "a" * 64)
            assert conn.execute(
                change,
                (*finalize[:4], (64 << 20) + 1, finalize[5]),
            ).fetchone() == (False,)
            if key == "verified":
                assert conn.execute(change, finalize).fetchone() == (True,)
            else:
                age_upload(seeded, key, past_grace=False)
                assert conn.execute(change, finalize).fetchone() == (False,)
                with psycopg.connect(
                    seeded.reconciler_dsn.get_secret_value()
                ) as cleanup:
                    assert cleanup.execute(
                        "SELECT moleculeflow.reconcile_input(%s,%s,'expire')",
                        (TENANT, identity),
                    ).fetchone() == (True,)
            assert conn.execute(change, finalize).fetchone() == (False,)
            assert conn.execute(
                change, (TENANT, identity, "reclaim", None, None, None)
            ).fetchone() == (False,)


@contextmanager
def live_artifact_api(settings: Settings) -> Iterator[httpx.Client]:
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False))
    with socket.socket() as listener, ThreadPoolExecutor(1) as runner:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        task = runner.submit(server.run, sockets=[listener])
        try:
            with httpx.Client(base_url=address, trust_env=False, timeout=3) as client:
                deadline = monotonic() + 4
                while not server.started and monotonic() < deadline:
                    if task.done():
                        task.result()
                        break
                    Event().wait(0.01)
                assert server.started
                yield client
        finally:
            server.should_exit = True
            task.result(8)


@pytest.mark.parametrize(
    "phase", ["root", "stage", "write", "fsync", "publish", "verify", "read"]
)
def test_t102_live_deadlines_hold_resources(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    entered, release = Event(), Event()
    owned: list[int] = []
    settings = seeded.settings.model_copy(
        update={
            "artifact_timeout_seconds": 1,
            "upload_streams": 1,
            "download_streams": 1,
        }
    )
    operation = {
        "root": "directory",
        "stage": "stage",
        "write": "write_all",
        "fsync": "fsync",
        "publish": "publish",
        "verify": "verify",
        "read": "read_input",
    }[phase]
    target = os if phase == "fsync" else local
    original = getattr(target, operation)
    path = f"/v1/artifacts/{INPUT}/content"
    downloading = phase in {"verify", "read"}

    def blocked(*args: Any, **kwargs: Any) -> Any:
        if phase == "root" and kwargs.get("exclusive") is not False:
            return original(*args, **kwargs)
        if phase == "fsync" and not stat.S_ISDIR(os.fstat(args[0]).st_mode):
            return original(*args, **kwargs)
        if phase != "root":
            owned.append(args[1] if phase == "publish" else args[0])
        if phase == "publish":
            original(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        for fd in owned:
            os.fstat(fd)
        if phase != "publish":
            return original(*args, **kwargs)
        return None

    monkeypatch.setattr(target, operation, blocked)

    def issue(client: httpx.Client) -> None:
        start = monotonic()
        if phase == "read":
            with client.stream("GET", path, headers=headers()) as response:
                assert response.status_code == 200
                with pytest.raises(httpx.RemoteProtocolError):
                    response.read()
        elif downloading:
            error(client.get(path, headers=headers()), 503)
        else:
            error(
                client.post("/v1/artifacts", headers=upload_headers(), content=b"x"),
                503,
            )
        elapsed = monotonic() - start
        print(f"live {phase}: response finished at {elapsed:.3f}s with I/O gate closed")
        assert 0.85 <= elapsed < 1.45
        assert not release.is_set()

    with live_artifact_api(settings) as client, ThreadPoolExecutor(1) as requests:
        request = requests.submit(issue, client)
        try:
            assert entered.wait(3)
            start = monotonic()
            assert client.get("/healthz").status_code == 200
            assert monotonic() - start < 0.4
            request.result(2)
            for fd in owned:
                os.fstat(fd)
            if phase in {"stage", "write", "fsync", "publish"}:
                with (
                    pytest.raises(BlockingIOError),
                    local.directory(seeded.root, exclusive=True),
                ):
                    pytest.fail("writer lock released with I/O still pending")
            if downloading:
                error(client.get(path, headers=headers()), 503)
            else:
                error(
                    client.post(
                        "/v1/artifacts", headers=upload_headers("busy"), content=b"x"
                    ),
                    503,
                )
        finally:
            release.set()
        monkeypatch.undo()
        deadline = monotonic() + 3
        while monotonic() < deadline:
            if downloading:
                recovered = client.get(path, headers=headers())
            else:
                recovered = client.post(
                    "/v1/artifacts", headers=upload_headers("recovered"), content=b"x"
                )
            if recovered.status_code in {200, 201}:
                break
            Event().wait(0.02)
        else:
            pytest.fail("stream slot was never returned")
        with psycopg.connect(seeded.admin) as conn:
            row = conn.execute(
                "SELECT a.state, u.staging_started_at IS NOT NULL,"
                " u.abandoned_at IS NOT NULL FROM moleculeflow.input_uploads u"
                " JOIN moleculeflow.artifacts a ON a.id = u.artifact_id"
                " WHERE u.key = 'upload'"
            ).fetchone()
        if downloading:
            assert row is None
        elif phase == "root":
            assert row == ("TOMBSTONED", False, True)
        else:
            assert row == ("RESERVED", True, False)


def test_t102_shared_policy_rejects_mismatched_process(seeded: Seeded) -> None:
    other = seeded.settings.model_copy(update={"global_artifact_bytes": 8 << 30})
    with api_process(seeded.settings) as authoritative, api_process(other) as mismatch:
        assert (
            authoritative.post(
                "/v1/artifacts", headers=upload_headers(), content=b"x"
            ).status_code
            == 201
        )
        error(mismatch.get("/readyz"), 503)
        error(
            mismatch.post(
                "/v1/artifacts", headers=upload_headers("mismatch"), content=b"x"
            ),
            503,
        )
    with psycopg.connect(seeded.admin) as conn:
        assert conn.execute(
            "SELECT count(*) FROM moleculeflow.input_uploads"
        ).fetchone() == (1,)


def test_t102_disconnect_during_publication_keeps_orphan(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    published, release, detached = Event(), Event(), Event()
    publish, close = local.publish, local.FileLease.close

    def block(root: int, fd: int, key: str, deadline: float) -> None:
        publish(root, fd, key, deadline)
        published.set()
        assert release.wait(5)
        os.fstat(fd)

    def observe(lease: local.FileLease, *args: Any, **kwargs: Any) -> None:
        close(lease, *args, **kwargs)
        detached.set()

    monkeypatch.setattr(local, "publish", block)
    monkeypatch.setattr(local.FileLease, "close", observe)
    with live_artifact_api(seeded.settings) as client:
        try:
            port = client.base_url.port
            assert port is not None
            with socket.create_connection(("127.0.0.1", port), timeout=3) as peer:
                fields = upload_headers() | {"Host": "localhost", "Content-Length": "1"}
                request = "POST /v1/artifacts HTTP/1.1\r\n" + "".join(
                    f"{key}: {value}\r\n" for key, value in fields.items()
                )
                peer.sendall(request.encode() + b"\r\nx")
                assert published.wait(3)
                peer.shutdown(socket.SHUT_RDWR)
            assert detached.wait(0.75)
            with (
                pytest.raises(BlockingIOError),
                local.directory(seeded.root, exclusive=True),
            ):
                pytest.fail("directory lock closed before disconnected writer finished")
        finally:
            release.set()
    key = age_upload(seeded, "upload", past_grace=True)
    assert (seeded.root / key).exists()
    assert reconcile_seeded(seeded) == (1, 1)
    assert not (seeded.root / key).exists()


def test_t102_repeated_cancellation_does_not_release_file_lease(tmp_path: Path) -> None:
    async def exercise() -> None:
        entered = asyncio.Event()
        release = Event()
        loop = asyncio.get_running_loop()
        async with local.FileWorkers(1) as workers:
            slot = asyncio.BoundedSemaphore(1)
            lease = await workers.acquire(slot)
            fd = await lease.run(lease.open_writer, tmp_path)

            def wait_on_fd() -> None:
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(4)
                os.fstat(fd)

            task = asyncio.create_task(lease.run(wait_on_fd))
            try:
                async with asyncio.timeout(2):
                    await entered.wait()
                task.cancel()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                lease.close()
                lease.close()
                with pytest.raises(BlockingIOError):
                    await workers.acquire(slot)
                os.fstat(fd)
            finally:
                lease.close()
                release.set()
            await workers.drained.wait()
            with pytest.raises(OSError):
                os.fstat(fd)

    asyncio.run(exercise())


def test_t102_upgrades_validated_001_and_rolls_back_failed_002(
    database: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, name = database
    reader = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_READER_DSN"], dbname=name, port=compose_port()
    )
    ledger = migrations.READ_LEDGER
    with psycopg.connect(admin) as conn:
        conn.execute("SET LOCAL search_path = pg_catalog")
        for version, path in enumerate(
            (migrations.BOOTSTRAP_PATH, migrations.LIFECYCLE_PATH)
        ):
            contents = path.read_bytes()
            conn.execute(contents.decode())
            conn.execute(
                "INSERT INTO moleculeflow_meta.schema_migrations"
                " (version, checksum_sha256) VALUES (%s, %s)",
                (version, sha256(contents).hexdigest()),
            )
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        error(client.get("/readyz"), 503)
        apply = migrations._execute_input_uploads

        def fail_after_ddl(
            conn: psycopg.Connection[tuple[object, ...]], script: str
        ) -> None:
            apply(conn, script)
            conn.execute("SELECT 1/0")

        with monkeypatch.context() as patch, psycopg.connect(admin) as conn:
            patch.setattr(migrations, "_execute_input_uploads", fail_after_ddl)
            with pytest.raises(psycopg.errors.DivisionByZero):
                migrations.migrate(conn)
        with psycopg.connect(admin, autocommit=True) as conn:
            assert conn.execute(ledger).fetchall() == migrations.SUPPORTED[:2]
            assert conn.execute(
                "SELECT to_regclass('moleculeflow.input_uploads')"
            ).fetchone() == (None,)
            assert migrations.migrate(conn)
            assert not migrations.migrate(conn)
            assert conn.execute(ledger).fetchall() == migrations.SUPPORTED
            assert client.get("/readyz").status_code == 200
            set_checksum = (
                "UPDATE moleculeflow_meta.schema_migrations SET checksum_sha256 = %s"
                " WHERE version = 2"
            )
            for obsolete in (
                "e276b139f41ceb32f6e135fc3768f5df5f88fdff4ab114745cffb92ec7de8da5",
                "16462d60c27b4e2fb0a0e98436d4567ea4e9482cede11d5eee5a7f06d2221981",
            ):
                conn.execute(set_checksum, (obsolete,))
                error(client.get("/readyz"), 503)
                with pytest.raises(
                    migrations.MigrationError, match="checksum mismatch"
                ):
                    migrations.migrate(conn)
            conn.execute(set_checksum, (migrations.SUPPORTED[2][1],))
            conn.execute("DROP INDEX moleculeflow.input_uploads_expiry")
            error(client.get("/readyz"), 503)
            with pytest.raises(migrations.MigrationError, match="schema mismatch"):
                migrations.migrate(conn)


def test_first_submit_and_replay_use_original_resolution(seeded: Seeded) -> None:
    with TestClient(create_app(seeded.settings)) as client:
        first = submit(client, seeded)
        assert first.status_code == 201, first.text
        job = first.json()
        check_schema("Job", job)
        assert job["state"] == "QUEUED"
        assert first.headers["Location"] == f"/v1/jobs/{job['job_id']}"
        with psycopg.connect(seeded.admin, connect_timeout=3) as conn:
            conn.execute(
                "UPDATE moleculeflow.models SET enabled=false, max_runtime_seconds=120"
            )
            conn.execute("UPDATE moleculeflow.tenants SET max_outstanding_jobs=0")
            conn.execute("UPDATE moleculeflow.artifacts SET state='TOMBSTONED'")
        replay = submit(
            client,
            seeded,
            config={"iterations": 1, "algorithm": "sha256-input-v1"},
            priority=2,
            max_runtime_seconds=60,
            seed=0,
        )
        assert replay.status_code == 200, replay.text
        assert replay.json() == job
        original_defaults = submit(client, seeded)
        assert original_defaults.status_code == 200
        assert original_defaults.json() == job
        error(submit(client, seeded, seed=1), 409, "IDEMPOTENCY_CONFLICT")
    assert seeded.counts() == (1, 1, 1, 1)


def test_boundaries_and_canonical_http_defaults(seeded: Seeded) -> None:
    with TestClient(create_app(seeded.settings)) as client:
        for status, data in (
            (400, b'{"seed":0,"seed":1}'),
            (400, b'{"seed":1e999}'),
            (400, b"\xff"),
            (413, b" " * (256 * 1024 + 1)),
        ):
            response = client.post(
                "/v1/jobs",
                content=iter([data[:131072], data[131072:]]),
                headers=headers() | {"Content-Type": "application/json"},
            )
            error(response, status)
        error(client.post("/v1/jobs", headers=headers(), content="text"), 415)
        error(submit(client, seeded, key=""), 400)
        error(submit(client, seeded, model_version_id="bad"), 422)
        error(submit(client, seeded, deadline_at=None), 422)
        first = submit(client, seeded, deadline_at="2026-11-18T04:00:00.01Z")
        second = submit(
            client,
            seeded,
            key="second",
            priority=2,
            seed=0,
            max_runtime_seconds=60,
            deadline_at="2026-11-18T09:30:00.010000000+05:30",
            config={"iterations": 1, "algorithm": "sha256-input-v1"},
        )
        for response in (first, second):
            assert response.status_code == 201, response.text
            check_schema("Job", response.json())
            assert response.json()["deadline_at"] == "2026-11-18T04:00:00.01Z"
        assert first.json()["job_id"] != second.json()["job_id"]
        assert first.json()["manifest_sha256"] == second.json()["manifest_sha256"]
    assert seeded.counts() == (2, 2, 2, 2)


@pytest.mark.parametrize(
    ("limit", "status", "code"),
    [("tenant", 429, "QUOTA_EXCEEDED"), ("global", 503, "CAPACITY_UNAVAILABLE")],
)
def test_exhausted_admission_skips_verification(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch, limit: str, status: int, code: str
) -> None:
    slots = asyncio.Semaphore(2)
    acquire = Mock(wraps=slots.acquire)
    verify = Mock(wraps=submission.verify_local_inputs)
    monkeypatch.setattr(slots, "acquire", acquire)
    monkeypatch.setattr(
        jobs,
        "asyncio",
        SimpleNamespace(Semaphore=lambda _: slots, timeout=asyncio.timeout),
    )
    monkeypatch.setattr(submission, "verify_local_inputs", verify)
    with TestClient(create_app(seeded.settings)) as client:
        first = submit(client, seeded)
        assert first.status_code == 201, first.text
        if limit == "global":
            monkeypatch.setattr(submission, "GLOBAL_JOB_LIMIT", 1)
        else:
            with psycopg.connect(seeded.admin) as conn:
                conn.execute(
                    "UPDATE moleculeflow.tenants SET max_outstanding_jobs=1 "
                    "WHERE id=%s",
                    (TENANT,),
                )
        acquire.reset_mock()
        verify.reset_mock()
        error(submit(client, seeded, key="new"), status, code)
        replay = submit(client, seeded)
        assert replay.status_code == 200 and replay.json() == first.json()
        error(submit(client, seeded, seed=1), 409, "IDEMPOTENCY_CONFLICT")
        calls = (acquire.call_count, verify.call_count)
        print(
            f"{limit} exhaustion returned {status}; "
            f"slot acquisitions/verifications={calls}"
        )
        assert calls == (0, 0)
    assert seeded.counts() == (1, 1, 1, 1)


def test_exhausted_tenant_leaves_verification_available(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    eligible_input = seeded.artifact(uuid4(), OTHER)
    with psycopg.connect(seeded.admin) as conn:
        conn.execute(
            "UPDATE moleculeflow.tenants SET max_outstanding_jobs=0 WHERE id=%s",
            (TENANT,),
        )
    verify = submission.verify_local_inputs
    progress: Queue[str] = Queue()
    release = Event()

    def observe(
        root: Path | None, artifacts: list[dict[str, Any]], timeout: int
    ) -> None:
        if artifacts[0]["tenant_id"] == TENANT:
            progress.put("entered verification")
            assert release.wait(10)
        verify(root, artifacts, timeout)

    monkeypatch.setattr(submission, "verify_local_inputs", observe)
    with (
        TestClient(create_app(seeded.settings)) as client,
        ThreadPoolExecutor(max_workers=3) as executor,
    ):

        def exhausted(key: str) -> httpx.Response:
            response = submit(client, seeded, key=key)
            progress.put(f"returned {response.status_code}")
            return response

        exhausted_requests = [executor.submit(exhausted, key) for key in ("one", "two")]
        try:
            stages = [progress.get(timeout=6) for _ in exhausted_requests]
            print(f"exhausted tenant request progress: {stages}")
            assert stages == ["returned 429", "returned 429"]
            eligible = executor.submit(
                submit, client, seeded, token=OTHER_TOKEN, inputs=[eligible_input]
            ).result(timeout=6)
            assert eligible.status_code == 201, eligible.text
        finally:
            release.set()
        for request in exhausted_requests:
            error(request.result(timeout=6), 429, "QUOTA_EXCEEDED")
    assert seeded.counts() == (1, 1, 1, 1)


@pytest.mark.parametrize("case", ["replay", "tenant", "global"])
def test_concurrent_submissions_are_serialized(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    tokens = (TOKEN, TOKEN)
    lock_ids = [TENANT]
    second_changes = {}
    if case == "global":
        monkeypatch.setattr(submission, "GLOBAL_JOB_LIMIT", 1)
        tokens = (TOKEN, OTHER_TOKEN)
        lock_ids.append(OTHER)
        second_changes["inputs"] = [seeded.artifact(uuid4(), OTHER)]

    both_prepared = Barrier(2, timeout=6)
    verify = submission.verify_local_inputs

    def wait_for_both(
        root: Path | None, artifacts: list[dict[str, Any]], timeout: int
    ) -> None:
        # Both preliminary transactions must finish before either write can start.
        both_prepared.wait()
        verify(root, artifacts, timeout)

    monkeypatch.setattr(submission, "verify_local_inputs", wait_for_both)
    with psycopg.connect(seeded.admin, autocommit=True, connect_timeout=3) as observer:
        if case != "global":
            observer.execute("UPDATE moleculeflow.tenants SET max_outstanding_jobs=1")
        assert seeded.settings.database_dsn is not None
        writer = seeded.settings.database_dsn.get_secret_value()
        name = f"t101-{uuid4().hex}"
        settings = seeded.settings.model_copy(
            update={
                "database_dsn": SecretStr(make_conninfo(writer, application_name=name))
            }
        )
        with (
            ThreadPoolExecutor(max_workers=2) as executor,
            TestClient(create_app(settings)) as client,
        ):
            with observer.transaction():
                blocker = observer.info.backend_pid
                observer.execute(
                    "SELECT id FROM moleculeflow.tenants WHERE id=ANY(%s) "
                    "ORDER BY id FOR UPDATE",
                    (lock_ids,),
                )
                one = executor.submit(submit, client, seeded, "one", tokens[0])
                two = executor.submit(
                    submit,
                    client,
                    seeded,
                    "one" if case == "replay" else "two",
                    tokens[1],
                    **second_changes,
                )
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    waiting = observer.execute(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE application_name=%s "
                        "AND cardinality(pg_blocking_pids(pid)) > 0",
                        (name,),
                    ).fetchone()
                    if waiting == (2,):
                        print(
                            "confirmed two writer sessions blocked before releasing "
                            f"tenant row (PID {blocker})"
                        )
                        break
                    observer.execute("SELECT pg_stat_clear_snapshot()")
                else:
                    pytest.fail("both independent PostgreSQL sessions must block")
            responses = sorted(
                (one.result(timeout=10), two.result(timeout=10)),
                key=lambda r: r.status_code,
            )
    if case == "replay":
        assert [r.status_code for r in responses] == [200, 201]
        assert responses[0].json() == responses[1].json()
    else:
        assert responses[0].status_code == 201
        if case == "global":
            error(responses[1], 503, "CAPACITY_UNAVAILABLE")
        else:
            error(responses[1], 429, "QUOTA_EXCEEDED")
    assert seeded.counts() == (1, 1, 1, 1)
    print(
        f"{case} race after both reached verification: HTTP "
        f"{[r.status_code for r in responses]}; "
        f"jobs/inputs/keys/events={seeded.counts()}"
    )


def test_tenant_isolation_and_invalid_references(seeded: Seeded) -> None:
    other = seeded.artifact(uuid4(), OTHER)
    unverified = seeded.artifact(uuid4(), state="RESERVED")
    wrong_kind = seeded.artifact(uuid4(), purpose="CANDIDATE")
    corrupted = seeded.artifact(uuid4())
    (seeded.root / UUID(corrupted["artifact_id"]).hex).write_bytes(b"x" * len(PAYLOAD))
    missing_bytes = seeded.artifact(uuid4())
    (seeded.root / UUID(missing_bytes["artifact_id"]).hex).unlink()
    symlink = seeded.artifact(uuid4())
    redirected_path = seeded.root / UUID(symlink["artifact_id"]).hex
    redirected_path.unlink()
    redirected_path.symlink_to(seeded.root / INPUT.hex)
    missing = {"artifact_id": str(uuid4()), "sha256": "a" * 64}
    wrong_sha = seeded.body()["inputs"][0] | {"sha256": "a" * 64}
    with TestClient(create_app(seeded.settings)) as client:
        for item in [other, missing, unverified, wrong_kind]:
            error(submit(client, seeded, inputs=[item]), 404)
        error(submit(client, seeded, inputs=[wrong_sha]), 422)
        for item in [corrupted, missing_bytes, symlink]:
            error(submit(client, seeded, inputs=[item]), 503, "INTEGRITY_FAILURE")
        error(submit(client, seeded, model_version_id=str(uuid4())), 404)
        error(submit(client, seeded, token=OPERATOR), 403)
        error(submit(client, seeded, token="unknown"), 401)
        error(submit(client, seeded, token=OTHER_TOKEN), 404)
        error(submit(client, seeded, config={"unexpected": 10}), 422)
        first = submit(client, seeded)
        second = submit(client, seeded, token=OTHER_TOKEN, inputs=[other])
        assert first.status_code == second.status_code == 201
        assert first.json()["job_id"] != second.json()["job_id"]
    assert seeded.counts() == (2, 2, 2, 2)
    with psycopg.connect(seeded.admin, connect_timeout=3) as conn:
        with pytest.raises(
            psycopg.errors.CheckViolation, match="manifest is immutable"
        ):
            conn.execute(
                "UPDATE moleculeflow.jobs "
                "SET manifest_bytes = %s, manifest_sha256 = %s",
                (b"{}", sha256(b"{}").hexdigest()),
            )


def test_atomic_rollback_after_event_insert_failure(
    seeded: Seeded, monkeypatch: pytest.MonkeyPatch
) -> None:
    persist = submission.persist

    async def fail_after_insert(
        cursor: submission.Cursor, tenant: UUID, key: str, prepared: submission.Prepared
    ) -> dict[str, Any]:
        await persist(cursor, tenant, key, prepared)
        await cursor.execute("SELECT 1 / 0")
        pytest.fail("fault SQL unexpectedly succeeded")

    with TestClient(create_app(seeded.settings)) as client:
        with monkeypatch.context() as patch:
            patch.setattr(submission, "persist", fail_after_insert)
            error(submit(client, seeded), 503)
        assert seeded.counts() == (0, 0, 0, 0)
        print("event failure left zero jobs, manifests, input rows, keys and events")
        assert submit(client, seeded).status_code == 201
    assert seeded.counts() == (1, 1, 1, 1)


def peak_rss_kib(pid: int) -> int:
    status = Path(f"/proc/{pid}/status").read_text()
    return int(
        next(line for line in status.splitlines() if line.startswith("VmHWM:")).split()[
            1
        ]
    )


@contextmanager
def api_process(
    settings: Settings, *, max_growth_kib: int | None = None
) -> Iterator[httpx.Client]:
    assert settings.database_dsn and settings.artifact_root and settings.tenant_tokens
    environment = {
        key: os.environ[key] for key in ("HOME", "PATH") if key in os.environ
    } | {
        "MOLECULEFLOW_DATABASE_DSN": settings.database_dsn.get_secret_value(),
        "MOLECULEFLOW_ARTIFACT_ROOT": str(settings.artifact_root),
        "MOLECULEFLOW_TENANT_TOKENS": settings.tenant_tokens.get_secret_value(),
    }
    if settings.artifact_database_dsn is not None:
        environment["MOLECULEFLOW_ARTIFACT_DATABASE_DSN"] = (
            settings.artifact_database_dsn.get_secret_value()
        )
    if settings.worker_database_dsn is not None:
        environment["MOLECULEFLOW_WORKER_DATABASE_DSN"] = (
            settings.worker_database_dsn.get_secret_value()
        )
    if settings.cursor_key is not None:
        environment["MOLECULEFLOW_CURSOR_KEY"] = settings.cursor_key.get_secret_value()
    for field in (
        "max_input_bytes",
        "tenant_artifact_bytes",
        "tenant_upload_reservations",
        "global_upload_reservations",
        "global_artifact_bytes",
    ):
        environment[f"MOLECULEFLOW_{field.upper()}"] = str(getattr(settings, field))
    with NamedTemporaryFile(mode="w") as password_file, socket.socket() as listener:
        if source := os.environ.get("PGPASSFILE"):
            roles = {
                conninfo_to_dict(dsn.get_secret_value()).get("user")
                for dsn in (
                    settings.database_dsn,
                    settings.artifact_database_dsn,
                    settings.worker_database_dsn,
                )
                if dsn is not None
            }
            for entry in Path(source).read_text().splitlines(keepends=True):
                fields = entry.split(":", 4)
                if len(fields) == 5 and fields[3] in roles:
                    password_file.write(entry)
            password_file.flush()
            environment["PGPASSFILE"] = password_file.name
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        child = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "moleculeflow.api:create_app",
                "--factory",
                "--fd",
                str(listener.fileno()),
                "--no-access-log",
                "--log-level",
                "warning",
            ],
            env=environment,
            pass_fds=(listener.fileno(),),
        )
        endpoint = f"http://127.0.0.1:{listener.getsockname()[1]}"
        try:
            with httpx.Client(
                base_url=endpoint, timeout=0.5, trust_env=False
            ) as client:
                deadline = monotonic() + 10
                started = Event()
                while monotonic() < deadline and child.poll() is None:
                    try:
                        if client.get("/readyz").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    started.wait(0.05)
                else:
                    pytest.fail("fresh API process did not become ready")
                baseline = peak_rss_kib(child.pid)
                yield client
                peak = peak_rss_kib(child.pid)
                print(
                    f"API PID {child.pid} peak RSS {peak} KiB, baseline {baseline} KiB"
                )
                if max_growth_kib is not None:
                    assert peak - baseline < max_growth_kib
        finally:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)


def test_lost_committed_response_and_restart(seeded: Seeded) -> None:
    upload_body = b"opaque binary used by the durable submission"
    upload_path = "/v1/artifacts"

    def app_dropping_response() -> ASGIApp:
        app = create_app(seeded.settings)

        async def drop_response(scope: Scope, receive: Receive, send: Send) -> None:
            async def drop(message: Message) -> None:
                if scope["type"] == "http" and message["type"] == "http.response.start":
                    assert message["status"] == 201
                    raise ConnectionResetError("test loses response after commit")
                await send(message)

            await app(scope, receive, drop)

        return drop_response

    with (
        TestClient(app_dropping_response()) as dropped_client,
        pytest.raises(ConnectionResetError),
    ):
        dropped_client.post(upload_path, headers=upload_headers(), content=upload_body)
    with TestClient(create_app(seeded.settings)) as test_client:
        upload = test_client.post(
            upload_path, headers=upload_headers(), content=upload_body
        )
        assert upload.status_code == 200
        metadata = upload.json()
        input_ref = {
            "artifact_id": metadata["artifact_id"],
            "sha256": metadata["sha256"],
        }
        error(submit(test_client, seeded, token=OTHER_TOKEN, inputs=[input_ref]), 404)
    artifact_path = f"{upload_path}/{metadata['artifact_id']}/content"
    with (
        TestClient(app_dropping_response()) as dropped_client,
        pytest.raises(ConnectionResetError),
    ):
        submit(dropped_client, seeded, inputs=[input_ref])
    assert (
        age_upload(seeded, "upload", past_grace=True)
        == UUID(metadata["artifact_id"]).hex
    )
    assert reconcile_seeded(seeded) == (0, 0)

    def persisted(dsn: str) -> tuple[Any, ...]:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            result = conn.execute(
                "SELECT j.id, j.manifest_version, j.manifest_bytes, "
                "j.manifest_sha256, k.request_hash FROM moleculeflow.jobs j "
                "JOIN moleculeflow.submission_keys k ON k.job_id=j.id"
            ).fetchone()
            assert result is not None
            return result

    before = persisted(seeded.admin)
    assert before[1] == 1
    check_schema("SubmissionManifestV1", json.loads(before[2]))
    assert sha256(before[2]).hexdigest() == before[3] != before[4]
    assert json.loads(before[2])["inputs"] == [input_ref]
    with psycopg.connect(seeded.admin, connect_timeout=3) as conn:
        conn.execute("UPDATE moleculeflow.models SET enabled=false")
    with api_process(seeded.settings) as client:
        first_replay = submit(client, seeded, inputs=[input_ref])
        assert first_replay.status_code == 200
        assert first_replay.json()["job_id"] == str(before[0])
    compose = compose_command()
    subprocess.run([*compose, "restart", "postgres"], check=True, timeout=40)
    subprocess.run(
        [*compose, "up", "-d", "--wait", "--wait-timeout", "45", "postgres"],
        check=True,
        timeout=55,
    )
    port = compose_port()
    after = persisted(make_conninfo(seeded.admin, port=port))
    assert before == after
    assert sha256(after[2]).hexdigest() == after[3]
    assert seeded.settings.database_dsn is not None
    assert seeded.settings.artifact_database_dsn is not None
    updated = seeded.settings.model_copy(
        update={
            "database_dsn": SecretStr(
                make_conninfo(
                    seeded.settings.database_dsn.get_secret_value(), port=port
                )
            ),
            "artifact_database_dsn": SecretStr(
                make_conninfo(
                    seeded.settings.artifact_database_dsn.get_secret_value(), port=port
                )
            ),
        }
    )
    with api_process(updated) as client:
        assert client.get("/readyz").status_code == 200
        replay = submit(client, seeded, inputs=[input_ref])
        assert replay.status_code == 200, replay.text
        assert replay.json()["job_id"] == str(after[0])
        assert replay.json()["manifest_sha256"] == after[3]
        upload_replay = client.post(
            upload_path, headers=upload_headers(), content=upload_body
        )
        assert upload_replay.status_code == 200 and upload_replay.json() == metadata
        downloaded = client.get(artifact_path, headers=headers())
        assert downloaded.content == upload_body
        assert downloaded.headers["X-Content-SHA256"] == metadata["sha256"]
    print(
        f"restart preserved job {after[0]}; independently recomputed digest {after[3]}"
    )


def test_000_upgrade_rollback_and_readiness(
    database: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, name = database
    reader = make_conninfo(
        os.environ["MOLECULEFLOW_TEST_READER_DSN"], dbname=name, port=compose_port()
    )
    with psycopg.connect(admin, connect_timeout=3) as conn:
        content = migrations.BOOTSTRAP_PATH.read_bytes()
        conn.execute(content.decode())
        conn.execute(
            "INSERT INTO moleculeflow_meta.schema_migrations "
            "(version, checksum_sha256) VALUES (0, %s)",
            (sha256(content).hexdigest(),),
        )
        original = conn.execute(
            "SELECT * FROM moleculeflow_meta.schema_migrations"
        ).fetchone()
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        error(client.get("/readyz"), 503)
        apply = migrations._execute_lifecycle

        def fail_after_ddl(
            conn: psycopg.Connection[tuple[object, ...]], script: str
        ) -> None:
            apply(conn, script)
            conn.execute("SELECT 1/0")

        with (
            monkeypatch.context() as patch,
            psycopg.connect(admin, connect_timeout=3) as conn,
        ):
            patch.setattr(migrations, "_execute_lifecycle", fail_after_ddl)
            with pytest.raises(psycopg.errors.DivisionByZero):
                migrations.migrate(conn)
        with psycopg.connect(admin, connect_timeout=3) as conn:
            assert conn.execute(
                "SELECT to_regnamespace('moleculeflow')"
            ).fetchone() == (None,)
            assert conn.execute(
                "SELECT * FROM moleculeflow_meta.schema_migrations"
            ).fetchall() == [original]
            conn.execute("SELECT 1")
            conn.commit()
            assert migrations.migrate(conn)
            assert not migrations.migrate(conn)
        assert client.get("/readyz").status_code == 200
        with psycopg.connect(admin, connect_timeout=3) as conn:
            conn.execute(
                "ALTER TABLE moleculeflow.jobs DROP COLUMN manifest_bytes CASCADE"
            )
        error(client.get("/readyz"), 503)
    print("000 preserved after DDL failure; 001 rerun exact; schema drift rejected")
