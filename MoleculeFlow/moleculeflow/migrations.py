import os
import sys
from hashlib import sha256
from pathlib import Path
from typing import cast

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

# Keep the gate and writer on the same database-scoped advisory lock.
MIGRATION_LOCK = 0x4D6F6C6563756C65
BOOTSTRAP_PATH = Path(__file__).resolve().parents[1] / "migrations/000_bootstrap.sql"
SUPPORTED = [(0, "9e56e4faef518a345904efaedfab15661eddd8e0a0fac974cfa3ea87878a6166")]
HAS_SCHEMA = "SELECT to_regnamespace('moleculeflow_meta') IS NOT NULL"
OBJECT_CATALOGS = """
    SELECT c.relname::text, c.oid
    FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
    WHERE c.relnamespace = 'pg_catalog'::regnamespace
      AND c.relkind = 'r' AND c.oid < 16384 AND NOT c.relisshared
      AND a.attname = 'oid' AND a.atttypid = 'oid'::regtype
      AND c.relname <> 'pg_largeobject_metadata'
    ORDER BY c.oid
"""
HAS_UNTRACKED_OBJECTS = sql.SQL("""
    WITH RECURSIVE temporary_objects(classid, objid) AS (
        SELECT 'pg_namespace'::regclass::oid, oid
        FROM pg_namespace WHERE nspname ~ '^pg_(toast_)?temp_[0-9]+$'
        UNION
        SELECT d.classid, d.objid
        FROM pg_depend d JOIN temporary_objects t
          ON (d.refclassid, d.refobjid) = (t.classid, t.objid)
        WHERE t.classid = 'pg_namespace'::regclass OR d.deptype IN ('a', 'i', 'P', 'S')
    )
    SELECT EXISTS (
        SELECT 1 FROM ({}) AS candidate
        WHERE NOT EXISTS (
            SELECT 1 FROM temporary_objects t
            WHERE (t.classid, t.objid) = (candidate.classid, candidate.objid)
        )
        UNION ALL SELECT 1 FROM pg_largeobject_metadata
        UNION ALL SELECT 1 FROM pg_subscription
          WHERE subdbid = (
              SELECT oid FROM pg_database WHERE datname = current_database()
          )
    )
""")
LOCK_LEDGER = "LOCK TABLE ONLY moleculeflow_meta.schema_migrations IN ACCESS SHARE MODE"
READ_LEDGER = """
    SELECT version, checksum_sha256 FROM moleculeflow_meta.schema_migrations
    ORDER BY version LIMIT 2
"""
READ_STRUCTURE = """
    SELECT c.relkind, c.relpersistence,
      c.relrowsecurity OR c.relforcerowsecurity
        OR EXISTS (SELECT 1 FROM pg_policy WHERE polrelid = c.oid),
      EXISTS (SELECT 1 FROM pg_rewrite WHERE ev_class = c.oid),
      EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = c.oid),
      EXISTS (SELECT 1 FROM pg_inherits WHERE c.oid IN (inhrelid, inhparent)),
      ARRAY(
        SELECT member.relname::text FROM pg_class member
        WHERE member.relnamespace = n.oid ORDER BY member.relname
      ),
      ARRAY(
        SELECT format('%s %s %s %s', a.attname, format_type(a.atttypid, a.atttypmod),
                      a.attnotnull, pg_get_expr(d.adbin, d.adrelid))
        FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON (a.attrelid, a.attnum) = (d.adrelid, d.adnum)
        WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY a.attnum
      ),
      ARRAY(
        SELECT CASE WHEN convalidated THEN pg_get_constraintdef(oid) END
        FROM pg_constraint WHERE conrelid = c.oid
        ORDER BY contype, conname
      )
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'moleculeflow_meta' AND c.relname = 'schema_migrations'
"""
EXPECTED_STRUCTURE = (
    "r",
    "p",
    False,
    False,
    False,
    False,
    ["schema_migrations", "schema_migrations_pkey"],
    [
        "version integer t ",
        "checksum_sha256 text t ",
        "applied_at timestamp with time zone t now()",
    ],
    [
        "CHECK ((checksum_sha256 ~ '^[0123456789abcdef]{64}$'::text))",
        "CHECK ((version >= 0))",
        "PRIMARY KEY (version)",
    ],
)


class MigrationError(RuntimeError):
    """A safe migration diagnostic suitable for logs or an operator."""


def _execute_bootstrap(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def validate_structure(structure: tuple[object, ...] | None) -> None:
    if structure != EXPECTED_STRUCTURE:
        raise MigrationError("migration ledger missing or schema mismatch")


def validate_history(history: list[tuple[object, ...]]) -> None:
    if not history:
        raise MigrationError("bootstrap record missing")
    if [row[0] for row in history] != [version for version, _ in SUPPORTED]:
        raise MigrationError("unsupported migration versions")
    if history != SUPPORTED:
        raise MigrationError("migration checksum mismatch")


def _has_untracked_objects(connection: psycopg.Connection[tuple[object, ...]]) -> bool:
    # Initdb reserves lower OIDs. Large objects can also have explicitly chosen OIDs.
    catalogs = connection.execute(OBJECT_CATALOGS).fetchall()
    objects = sql.SQL(" UNION ALL ").join(
        sql.SQL(
            "SELECT {}::oid AS classid, oid AS objid FROM {} WHERE oid >= 16384"
        ).format(sql.Literal(oid), sql.Identifier("pg_catalog", cast(str, name)))
        for name, oid in catalogs
    )
    return connection.execute(HAS_UNTRACKED_OBJECTS.format(objects)).fetchone() == (
        True,
    )


def migrate(connection: psycopg.Connection[tuple[object, ...]]) -> bool:
    """Apply migration 000 in one top-level transaction, or report an exact match."""
    version, digest = SUPPORTED[0]
    contents = BOOTSTRAP_PATH.read_bytes()
    if sha256(contents).hexdigest() != digest:
        raise MigrationError(
            "shipped bootstrap SQL differs from the supported checksum"
        )
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise MigrationError("migration requires an idle connection")
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE")
        connection.execute("SET LOCAL search_path = pg_catalog")
        connection.execute("SET LOCAL lock_timeout = '10s'")
        connection.execute("SET LOCAL statement_timeout = '12s'")
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        if connection.execute(HAS_SCHEMA).fetchone() == (True,):
            validate_structure(connection.execute(READ_STRUCTURE).fetchone())
            connection.execute(LOCK_LEDGER)
            validate_structure(connection.execute(READ_STRUCTURE).fetchone())
            validate_history(connection.execute(READ_LEDGER).fetchall())
            return False
        if _has_untracked_objects(connection):
            raise MigrationError("database contains untracked objects before bootstrap")
        _execute_bootstrap(connection, contents.decode("utf-8"))
        connection.execute(
            "INSERT INTO moleculeflow_meta.schema_migrations (version, checksum_sha256)"
            " VALUES (%s, %s)",
            (version, digest),
        )
    return True


def main() -> int:
    dsn = os.environ.get("MOLECULEFLOW_MIGRATION_DSN")
    if not dsn:
        print(
            "Set MOLECULEFLOW_MIGRATION_DSN to the migration role connection.",
            file=sys.stderr,
        )
        return 1
    try:
        with psycopg.connect(dsn, connect_timeout=3) as connection:
            applied = migrate(connection)
    except MigrationError as error:
        print(
            f"Migration rejected ({error}). Verify the database or restore it.",
            file=sys.stderr,
        )
        return 1
    except psycopg.errors.LockNotAvailable:
        print(
            "Migration lock wait timed out. Check for an active migrator and retry.",
            file=sys.stderr,
        )
        return 1
    except (OSError, psycopg.Error) as error:
        print(
            f"Migration failed ({type(error).__name__}). "
            "Check SQL, database access and role grants.",
            file=sys.stderr,
        )
        return 1
    print("Migration 000 applied." if applied else "Migration 000 already applied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
