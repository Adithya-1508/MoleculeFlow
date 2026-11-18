import asyncio
import logging
import os
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.abc import Params, QueryNoTemplate
from psycopg.conninfo import make_conninfo
from psycopg.pq import TransactionStatus
from pydantic import SecretStr

from moleculeflow import api, migrations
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


def check_ready(client: TestClient, status: int, reason: str) -> httpx.Response:
    start = monotonic()
    response: httpx.Response = client.get("/readyz")
    elapsed = monotonic() - start
    print(f"GET /readyz {reason}: {response.status_code} in {elapsed:.3f}s")
    assert elapsed < 5
    assert response.status_code == status
    if status == 200:
        assert response.json() == {"status": "ok", "api_version": "v1"}
    else:
        assert_unavailable(response)
    return response


def assert_unavailable(response: httpx.Response) -> None:
    assert response.status_code == 503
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
    assert [row[:2] for row in before] == migrations.SUPPORTED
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
        ("forced row security", True, f"ALTER TABLE {LEDGER} FORCE ROW LEVEL SECURITY"),
        (
            "ledger policy",
            True,
            f"CREATE POLICY ledger_policy ON {LEDGER} USING (true)",
        ),
        (
            "ledger trigger",
            True,
            "CREATE FUNCTION public.suppress_ledger_delete() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ BEGIN RETURN NULL; END; $$;"
            f"CREATE TRIGGER suppress_delete BEFORE DELETE ON {LEDGER} "
            "FOR EACH ROW EXECUTE FUNCTION public.suppress_ledger_delete()",
        ),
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
        ("newer only", True, f"DELETE FROM {LEDGER} WHERE version = 0"),
        (
            "additional version",
            True,
            f"INSERT INTO {LEDGER} SELECT {len(migrations.SUPPORTED)}, checksum_sha256 "
            f"FROM {LEDGER} WHERE version = 0",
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


def test_ledger_delete_rewrite_rule(database: tuple[str, str]) -> None:
    admin, reader = database
    assert migrate(admin)
    with psycopg.connect(admin, connect_timeout=3) as connection:
        connection.execute(
            f"CREATE RULE suppress_delete AS ON DELETE TO {LEDGER} DO INSTEAD NOTHING"
        )
        assert connection.execute(f"DELETE FROM {LEDGER}").rowcount == 0
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        check_ready(client, 503, "ledger DELETE rewrite rule")
    with pytest.raises(migrations.MigrationError, match="schema mismatch"):
        migrate(admin)
    assert len(ledger(reader)) == len(migrations.SUPPORTED)


@pytest.mark.parametrize(
    ("kind", "statement"),
    [
        ("table", "CREATE TABLE public.orphaned_migration_object (id int)"),
        ("schema", "CREATE SCHEMA orphaned_migration_objects"),
        (
            "routine",
            "CREATE FUNCTION public.orphan() RETURNS int LANGUAGE SQL AS 'SELECT 1'",
        ),
        ("type", "CREATE DOMAIN public.orphan AS int"),
        ("extension", "CREATE EXTENSION hstore"),
        ("collation", 'CREATE COLLATION public.orphan FROM pg_catalog."C"'),
        ("large object", "SELECT lo_from_bytea(0, decode('010203', 'hex'))"),
        ("explicit low-OID large object", "SELECT lo_create(42)"),
        ("cast between pinned types", "CREATE CAST (date AS integer) WITH INOUT"),
        ("foreign-data wrapper", "CREATE FOREIGN DATA WRAPPER orphan"),
        (
            "access method",
            "CREATE ACCESS METHOD orphan TYPE TABLE HANDLER heap_tableam_handler",
        ),
        ("publication", "CREATE PUBLICATION orphan"),
        (
            "text search configuration",
            "CREATE TEXT SEARCH CONFIGURATION public.orphan "
            "(COPY = pg_catalog.english)",
        ),
        (
            "default privileges",
            "ALTER DEFAULT PRIVILEGES GRANT SELECT ON TABLES TO moleculeflow_readiness",
        ),
    ],
)
def test_refuses_untracked_objects(
    database: tuple[str, str], kind: str, statement: str
) -> None:
    admin, reader = database
    with psycopg.connect(admin, autocommit=True, connect_timeout=3) as connection:
        connection.execute(statement)
        assert_dirty_database(connection, reader, kind)


def assert_dirty_database(
    connection: psycopg.Connection[tuple[object, ...]], reader: str, kind: str
) -> None:
    rejection = None
    try:
        migrations.migrate(connection)
    except migrations.MigrationError as error:
        rejection = error
    metadata = connection.execute(
        "SELECT to_regnamespace('moleculeflow_meta') IS NOT NULL"
    ).fetchone()
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        response = client.get("/readyz")
    print(
        f"{kind}: rejected={rejection is not None}, metadata={metadata}, "
        f"readiness HTTP {response.status_code}"
    )
    assert rejection is not None and "untracked" in str(rejection)
    assert metadata == (False,)
    assert_unavailable(response)


def test_refuses_database_subscription(database: tuple[str, str]) -> None:
    admin, reader = database
    with psycopg.connect(admin, autocommit=True, connect_timeout=3) as connection:
        connection.execute(
            "CREATE SUBSCRIPTION orphan CONNECTION 'dbname=unused' PUBLICATION unused "
            "WITH (connect = false, slot_name = NONE)"
        )
        try:
            assert_dirty_database(connection, reader, "database subscription")
        finally:
            connection.execute("DROP SUBSCRIPTION orphan")


def test_bootstrap_allows_session_temporary_objects(database: tuple[str, str]) -> None:
    admin, reader = database
    with psycopg.connect(admin, autocommit=True, connect_timeout=3) as temporary:
        temporary.execute(
            "CREATE TEMP TABLE scratch "
            "(id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,"
            " payload text DEFAULT 'temporary' CHECK (length(payload) > 0));"
            "CREATE INDEX ON scratch (payload);"
            "CREATE TEMP VIEW scratch_view AS SELECT * FROM scratch;"
            "INSERT INTO scratch DEFAULT VALUES"
        )
        assert migrate(admin)
        assert temporary.execute("SELECT * FROM scratch_view").fetchone() == (
            1,
            "temporary",
        )
        with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
            check_ready(
                client, 200, "bootstrap with live temporary objects in another session"
            )


def test_malformed_dsn_does_not_leak(caplog: pytest.LogCaptureFixture) -> None:
    secret = f"synthetic-{uuid4().hex}"
    dsn = f"postgresql:/readiness_user:{secret}@localhost/db"
    with caplog.at_level(logging.DEBUG):
        with TestClient(create_app(Settings(database_dsn=SecretStr(dsn)))) as client:
            assert client.get("/healthz").json() == {
                "status": "ok",
                "api_version": "v1",
            }
            response = check_ready(client, 503, "invalid connection configuration")
    exposed = (
        caplog.text
        + response.text
        + "".join(record.exc_text or "" for record in caplog.records)
    )
    assert secret not in exposed, "synthetic credential escaped into diagnostics"
    assert dsn not in exposed, "malformed DSN escaped into diagnostics"
    assert "database configuration invalid" in caplog.text
    assert not any(record.exc_info for record in caplog.records)
    assert not any(record.name.startswith("psycopg") for record in caplog.records)


def test_readiness_deadline_releases_transaction_and_connection(
    database: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, reader = database
    assert migrate(admin)
    app = create_app(Settings(database_dsn=SecretStr(reader)))
    execute = psycopg.AsyncConnection.execute
    deadlines: list[asyncio.Timeout] = []
    interrupted: list[int] = []
    waiting_for_cancel = asyncio.Event()

    def deadline(seconds: float) -> asyncio.Timeout:
        assert seconds == 2
        scope = asyncio.timeout(seconds)
        deadlines.append(scope)
        return scope

    async def interrupt_after_shared_lock(
        connection: psycopg.AsyncConnection[tuple[object, ...]],
        query: QueryNoTemplate,
        params: Params | None = None,
        *,
        prepare: bool | None = None,
        binary: bool = False,
    ) -> psycopg.AsyncCursor[tuple[object, ...]]:
        cursor = await execute(
            connection, query, params, prepare=prepare, binary=binary
        )
        if query == migrations.READ_STRUCTURE and len(interrupted) < 2:
            assert connection.info.transaction_status == TransactionStatus.INTRANS
            interrupted.append(connection.info.backend_pid)
            if len(interrupted) == 1:
                deadlines[-1].reschedule(asyncio.get_running_loop().time())
            else:
                waiting_for_cancel.set()
            await asyncio.Event().wait()
        return cursor

    def assert_cleanup(pid: int) -> None:
        with psycopg.connect(admin, connect_timeout=3) as connection:
            assert connection.execute(
                "SELECT state, xact_start FROM pg_stat_activity WHERE pid = %s", (pid,)
            ).fetchone() == ("idle", None)
            assert connection.execute(
                "SELECT pg_try_advisory_xact_lock(%s)", (migrations.MIGRATION_LOCK,)
            ).fetchone() == (True,)

    async def run() -> None:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                assert_unavailable(await client.get("/readyz"))
                assert deadlines[-1].expired()
                assert_cleanup(interrupted[0])
                print(
                    "readiness timeout: HTTP 503, idle backend, exclusive lock acquired"
                )
                request = asyncio.create_task(client.get("/readyz"))
                await asyncio.wait_for(waiting_for_cancel.wait(), timeout=1)
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
                assert not deadlines[-1].expired()
                assert_cleanup(interrupted[1])
                assert (await client.get("/readyz")).status_code == 200
                print(
                    "external cancellation propagated; next readiness returned HTTP 200"
                )

    monkeypatch.setattr(api, "asyncio", SimpleNamespace(timeout=deadline))
    monkeypatch.setattr(psycopg.AsyncConnection, "execute", interrupt_after_shared_lock)
    asyncio.run(run())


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
    assert len(ledger(reader)) == len(migrations.SUPPORTED)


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
        second_applied = second.result(timeout=5)
    before = ledger(reader)
    assert [row[:2] for row in before] == migrations.SUPPORTED
    for _ in range(2):
        assert not migrate(admin)
        assert ledger(reader) == before
    print(f"first applied; second applied={second_applied}; persisted ledger: {before}")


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
    assert not migrate(admin)
    assert ledger(reader) == prior
    with TestClient(create_app(Settings(database_dsn=SecretStr(reader)))) as client:
        check_ready(client, 200, "bootstrapped after restart")
    print(f"after Compose restart: ledger={prior}, sentinel={sentinel}")
