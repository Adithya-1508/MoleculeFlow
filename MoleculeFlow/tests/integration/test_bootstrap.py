import os
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from moleculeflow import migrations
from moleculeflow.api import create_app
from moleculeflow.settings import Settings

pytestmark = pytest.mark.m0
LEDGER = "moleculeflow_meta.schema_migrations"


@pytest.fixture
def database() -> Iterator[tuple[str, str]]:
    admin = os.environ["MOLECULEFLOW_TEST_ADMIN_DSN"]
    reader = os.environ["MOLECULEFLOW_TEST_READER_DSN"]
    name = f"t003_{uuid4().hex}"
    with psycopg.connect(admin, autocommit=True, connect_timeout=3) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(admin, dbname=name), make_conninfo(reader, dbname=name)
        finally:
            connection.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


def migrate(dsn: str) -> bool:
    with psycopg.connect(dsn, connect_timeout=3) as connection:
        return migrations.migrate(connection)


def ledger(dsn: str) -> list[tuple[object, ...]]:
    with psycopg.connect(dsn, connect_timeout=3) as connection:
        return connection.execute(f"SELECT * FROM {LEDGER} ORDER BY version").fetchall()


def check_ready(client: TestClient, status: int, reason: str) -> None:
    start = monotonic()
    response = client.get("/readyz")
    elapsed = monotonic() - start
    print(f"GET /readyz {reason}: {response.status_code} in {elapsed:.3f}s")
    assert elapsed < 5
    assert response.status_code == status
    if status == 200:
        assert response.json() == {"status": "ok", "api_version": "v1"}
    else:
        body = response.json()
        UUID(body.pop("request_id"))
        assert body == {
            "code": "STORAGE_UNAVAILABLE",
            "message": "Required storage is unavailable.",
            "retryable": True,
            "details": [],
        }
        assert 1 <= int(response.headers["Retry-After"]) <= 60


def test_bootstrap(database: tuple[str, str]) -> None:
    admin, reader = database
    with psycopg.connect(reader, connect_timeout=3) as connection:
        assert connection.execute("SELECT 1").fetchone() == (1,)
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "api_version": "v1"}
        check_ready(client, 503, "absent ledger with connectivity")
        assert migrate(admin)
        check_ready(client, 200, "exact ledger")
    before = ledger(reader)
    digest = sha256(Path("migrations/000_bootstrap.sql").read_bytes()).hexdigest()
    assert len(before) == 1
    assert before[0][:2] == (0, digest)
    assert before[0][2] is not None
    for _ in range(2):
        assert not migrate(admin)
        assert ledger(reader) == before
    print(f"exact persisted migration after two reruns: {before}")
    with psycopg.connect(reader, connect_timeout=3) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(f"DELETE FROM {LEDGER}")


@pytest.mark.parametrize(
    ("reason", "bootstrap", "statement"),
    [
        ("orphan metadata schema", False, "CREATE SCHEMA moleculeflow_meta"),
        (
            "orphan metadata relation",
            True,
            "CREATE TABLE moleculeflow_meta.orphan (id int)",
        ),
        ("missing row", True, f"DELETE FROM {LEDGER}"),
        (
            "checksum mismatch",
            True,
            f"UPDATE {LEDGER} SET checksum_sha256 = repeat('0',64)",
        ),
        (
            "schema mismatch",
            True,
            f"ALTER TABLE {LEDGER} DROP CONSTRAINT checksum_format",
        ),
        (
            "unvalidated constraint",
            True,
            f"ALTER TABLE {LEDGER} ADD CHECK (version = 42) NOT VALID",
        ),
        ("newer only", True, f"UPDATE {LEDGER} SET version = 1"),
        (
            "additional version",
            True,
            f"INSERT INTO {LEDGER} SELECT 1, checksum_sha256 FROM {LEDGER}",
        ),
        ("partial ledger", True, f"ALTER TABLE {LEDGER} DROP COLUMN applied_at"),
    ],
)
def test_reject_inconsistent_history(
    database: tuple[str, str], reason: str, bootstrap: bool, statement: str
) -> None:
    admin, reader = database
    if bootstrap:
        assert migrate(admin)
    with psycopg.connect(admin, connect_timeout=3) as connection:
        connection.execute(statement)
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        check_ready(client, 503, reason)
    with pytest.raises(migrations.MigrationError):
        migrate(admin)


def test_required_dependencies(database: tuple[str, str], tmp_path: Path) -> None:
    admin, reader = database
    assert migrate(admin)
    missing = tmp_path / "artifacts"
    with TestClient(
        create_app(Settings(database_dsn=SecretStr(reader), artifact_root=missing))
    ) as client:
        check_ready(client, 503, "missing configured artifact directory")
        missing.mkdir()
        check_ready(client, 200, "healthy configured artifact directory")
    unreachable = make_conninfo(reader, host="127.0.0.1", port=1)
    with TestClient(
        create_app(Settings(database_dsn=SecretStr(unreachable)))
    ) as client:
        assert client.get("/healthz").status_code == 200
        check_ready(client, 503, "unreachable database")


@pytest.mark.parametrize(
    ("reason", "statement", "params"),
    [
        (
            "exclusive advisory lock",
            "SELECT pg_advisory_xact_lock(%s)",
            (migrations.MIGRATION_LOCK,),
        ),
        ("exclusive table lock", f"LOCK TABLE {LEDGER} IN ACCESS EXCLUSIVE MODE", ()),
    ],
)
def test_lock_over_healthy_ledger(
    database: tuple[str, str], reason: str, statement: str, params: tuple[int, ...]
) -> None:
    admin, reader = database
    assert migrate(admin)
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        check_ready(client, 200, "before lock")
        with psycopg.connect(admin, connect_timeout=3) as locked:
            locked.execute(statement, params)
            check_ready(client, 503, reason)
        check_ready(client, 200, "after lock release")


def test_modified_sql_is_rejected(
    database: tuple[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    admin, reader = database
    modified = tmp_path / "000_bootstrap.sql"
    modified.write_bytes(migrations.BOOTSTRAP_PATH.read_bytes() + b"\n")
    monkeypatch.setattr(migrations, "BOOTSTRAP_PATH", modified)
    with pytest.raises(migrations.MigrationError, match="supported checksum"):
        migrate(admin)
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        check_ready(client, 503, "after rejecting altered SQL")


def test_rollback(database: tuple[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    admin, reader = database
    apply = migrations._execute_bootstrap

    def fail_after_ddl(
        connection: psycopg.Connection[tuple[object, ...]], script: str
    ) -> None:
        apply(connection, script)
        assert connection.execute(f"SELECT count(*) FROM {LEDGER}").fetchone() == (0,)
        print("bootstrap DDL visible inside the transaction before injected failure")
        connection.execute("SELECT 1 / 0")

    with monkeypatch.context() as patch:
        patch.setattr(migrations, "_execute_bootstrap", fail_after_ddl)
        with pytest.raises(psycopg.errors.DivisionByZero):
            migrate(admin)
    with psycopg.connect(admin, connect_timeout=3) as observer:
        assert observer.execute(
            "SELECT to_regnamespace('moleculeflow_meta')"
        ).fetchone() == (None,)
        print("independent connection confirmed the schema and ledger rolled back")
    assert migrate(admin)
    assert len(ledger(reader)) == 1


def test_concurrent_runners(
    database: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, reader = database
    apply = migrations._execute_bootstrap
    locked = Event()
    release = Event()
    second_connected = Event()
    pids: dict[str, int] = {}

    def pause(connection: psycopg.Connection[tuple[object, ...]], script: str) -> None:
        apply(connection, script)
        locked.set()
        assert release.wait(timeout=8)

    def run(name: str) -> bool:
        with psycopg.connect(admin, connect_timeout=3) as connection:
            pids[name] = connection.info.backend_pid
            if name == "second":
                second_connected.set()
            return migrations.migrate(connection)

    monkeypatch.setattr(migrations, "_execute_bootstrap", pause)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(run, "first")
        try:
            assert locked.wait(timeout=3)
            second = executor.submit(run, "second")
            assert second_connected.wait(timeout=3)
            with psycopg.connect(admin, autocommit=True, connect_timeout=3) as observer:
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    blocked = observer.execute(
                        "SELECT pg_blocking_pids(%s)", (pids["second"],)
                    ).fetchone()
                    if blocked == ([pids["first"]],):
                        print(
                            f"observed runner {pids['second']} blocked by {blocked[0]}"
                        )
                        break
                else:
                    pytest.fail("second runner never waited on the first runner")
            with TestClient(
                create_app(Settings(database_dsn=SecretStr(reader)))
            ) as client:
                check_ready(client, 503, "advisory lock held with uncommitted DDL")
        finally:
            release.set()
        assert first.result(timeout=5)
        assert not second.result(timeout=5)
    before = ledger(reader)
    assert len(before) == 1
    for _ in range(2):
        assert not migrate(admin)
        assert ledger(reader) == before
    print(f"first applied, second already applied, persisted ledger: {before}")


def test_restart_persistence() -> None:
    admin = os.environ["MOLECULEFLOW_TEST_ADMIN_DSN"]
    reader = os.environ["MOLECULEFLOW_TEST_READER_DSN"]
    project = os.environ["MOLECULEFLOW_TEST_COMPOSE_PROJECT"]
    compose = ["docker", "compose", "-f", "deploy/compose.yaml", "-p", project]
    sentinel = uuid4()
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        with psycopg.connect(reader, connect_timeout=3) as connection:
            assert connection.execute("SELECT 1").fetchone() == (1,)
        check_ready(client, 503, "unbootstrapped before restart test")
        assert migrate(admin)
        check_ready(client, 200, "bootstrapped before restart")
        prior = ledger(reader)
        with psycopg.connect(admin, connect_timeout=3) as connection:
            connection.execute(
                "CREATE TABLE public.t003_sentinel (id uuid PRIMARY KEY)"
            )
            connection.execute(
                "INSERT INTO public.t003_sentinel VALUES (%s)", (sentinel,)
            )

    subprocess.run([*compose, "restart", "postgres"], check=True, timeout=40)
    subprocess.run(
        [*compose, "up", "-d", "--wait", "--wait-timeout", "45", "postgres"],
        check=True,
        timeout=55,
    )
    address = subprocess.check_output(
        [*compose, "port", "postgres", "5432"], text=True, timeout=5
    )
    port = address.strip().rsplit(":", 1)[1]
    admin = make_conninfo(admin, port=port)
    reader = make_conninfo(reader, port=port)
    assert ledger(reader) == prior
    with psycopg.connect(admin, connect_timeout=3) as connection:
        assert connection.execute("SELECT id FROM public.t003_sentinel").fetchone() == (
            sentinel,
        )
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        check_ready(client, 200, "bootstrapped after restart")
    print(f"after Compose restart: ledger={prior}, sentinel={sentinel}")
