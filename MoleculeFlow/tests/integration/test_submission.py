import asyncio
import json
import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from queue import Queue
from threading import Barrier, Event
from time import monotonic
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
from pydantic import SecretStr
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from moleculeflow import migrations
from moleculeflow.api import create_app, database_pool
from moleculeflow.settings import Settings
from src.moleculeflow.api import jobs
from src.moleculeflow.artifacts import local
from src.moleculeflow.artifacts.reconcile import reconcile
from src.moleculeflow.db import submission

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
            "adapter_sha256, config_schema_id, resources, max_runtime_seconds) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,60)",
            (
                MODEL,
                "mock-sha256-v1",
                "a" * 64,
                "mock",
                "b" * 64,
                "mock-config-v1",
                Jsonb(RESOURCES),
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
    )
    fixture = Seeded(admin, settings, tmp_path)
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
            capacity_mib = 96
            error(
                client.post(
                    "/v1/artifacts", headers=upload_headers("second"), content=b"x"
                ),
                503,
            )
        else:
            assert uploaded.status_code == 201, uploaded.text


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
    dsn = seeded.settings.artifact_database_dsn
    assert dsn is not None

    async def run() -> tuple[int, int]:
        async with database_pool(dsn) as pool:
            return await reconcile(pool, seeded.root)

    return asyncio.run(run())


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
        with monkeypatch.context() as patch:
            if after_publish:
                with psycopg.connect(seeded.admin) as conn:
                    conn.execute("""
                        CREATE FUNCTION public.reject_input_verification()
                        RETURNS trigger
                        LANGUAGE plpgsql AS $$
                        BEGIN RAISE EXCEPTION 'test registration failure'; END $$;
                        CREATE TRIGGER reject_input_verification BEFORE UPDATE
                        ON moleculeflow.artifacts FOR EACH ROW
                        WHEN (NEW.state = 'VERIFIED')
                        EXECUTE FUNCTION public.reject_input_verification()
                    """)
            else:
                patch.setattr(local, "publish", fail_publish)
            error(
                client.post("/v1/artifacts", headers=upload_headers(), content=b"x"),
                503,
            )
        if after_publish:
            with psycopg.connect(seeded.admin) as conn:
                conn.execute(
                    "DROP TRIGGER reject_input_verification ON moleculeflow.artifacts"
                )
        key = age_upload(seeded, "upload", past_grace=False)
        assert (seeded.root / key).exists() is after_publish
        assert (seeded.root / local.temporary_name(key)).exists() is not after_publish
        assert reconcile_seeded(seeded) == (1, 0)
        restrictive = seeded.settings.model_copy(
            update={"tenant_artifact_bytes": len(PAYLOAD) + (64 << 20)}
        )
        with TestClient(create_app(restrictive)) as limited:
            error(
                limited.post(
                    "/v1/artifacts", headers=upload_headers("new-key"), content=b"x"
                ),
                429,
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


def test_atomic_rollback_after_event_insert_failure(seeded: Seeded) -> None:
    with psycopg.connect(seeded.admin, connect_timeout=3) as conn:
        conn.execute("""
            CREATE FUNCTION public.reject_test_event() RETURNS trigger
            LANGUAGE plpgsql AS
            $$ BEGIN RAISE EXCEPTION 'test event failure'; END $$;
            CREATE TRIGGER reject_test_event BEFORE INSERT ON moleculeflow.events
                FOR EACH ROW EXECUTE FUNCTION public.reject_test_event()
        """)
    with TestClient(create_app(seeded.settings)) as client:
        error(submit(client, seeded), 503)
        assert seeded.counts() == (0, 0, 0, 0)
        print("event failure left zero jobs, manifests, input rows, keys and events")
        with psycopg.connect(seeded.admin, connect_timeout=3) as conn:
            conn.execute("DROP TRIGGER reject_test_event ON moleculeflow.events")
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
    environment = os.environ | {
        "MOLECULEFLOW_DATABASE_DSN": settings.database_dsn.get_secret_value(),
        "MOLECULEFLOW_ARTIFACT_ROOT": str(settings.artifact_root),
        "MOLECULEFLOW_TENANT_TOKENS": settings.tenant_tokens.get_secret_value(),
    }
    if settings.artifact_database_dsn is not None:
        environment["MOLECULEFLOW_ARTIFACT_DATABASE_DSN"] = (
            settings.artifact_database_dsn.get_secret_value()
        )
    for field in (
        "max_input_bytes",
        "tenant_artifact_bytes",
        "tenant_upload_reservations",
        "global_upload_reservations",
        "global_artifact_bytes",
    ):
        environment[f"MOLECULEFLOW_{field.upper()}"] = str(getattr(settings, field))
    with socket.socket() as listener:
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
