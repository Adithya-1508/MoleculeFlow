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
LIFECYCLE_PATH = BOOTSTRAP_PATH.with_name("001_lifecycle.sql")
INPUT_UPLOADS_PATH = BOOTSTRAP_PATH.with_name("002_input_uploads.sql")
JOB_QUERIES_PATH = BOOTSTRAP_PATH.with_name("003_job_queries.sql")
WORKER_CLAIMS_PATH = BOOTSTRAP_PATH.with_name("004_worker_claims.sql")
LEASE_RENEWAL_PATH = BOOTSTRAP_PATH.with_name("005_lease_renewal.sql")
RESULT_PUBLICATION_PATH = BOOTSTRAP_PATH.with_name("006_result_publication.sql")
RETENTION_PATH = BOOTSTRAP_PATH.with_name("007_retention.sql")
SUPPORTED = [
    (0, "9e56e4faef518a345904efaedfab15661eddd8e0a0fac974cfa3ea87878a6166"),
    (1, "2276911c55fa49c6aadb5cd076643d08d10c24f9da04200a196cd13fe1e7675b"),
    (2, "ee7260f556bf57450b6bb4547757297f98508d7f28759f74ace976971729ccc3"),
    (3, "5d807fc1ecd15a9ffcd08ab275eb8e52f1c701742574b6bf6a2a7456463857f2"),
    (4, "009959e7b678485022c7f9de04e0c9eb5f72dda2a621608ef784b4751f10cb70"),
    (5, "f0963a1713ab44645aca1040b1feeed170784c4414375c2aa843f1baa090a730"),
    (6, "a49a157ab84dbd2160a2d8ffe970e058cc26395a958286e6799d2076b5d41ae0"),
    (7, "6bef232f1b90b42f1a17ac338129ad5a8381c3b02220748e832abfdf14a6d4bf"),
]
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
    ORDER BY version LIMIT 9
"""
HAS_LIFECYCLE = "SELECT to_regnamespace('moleculeflow') IS NOT NULL"
READ_LIFECYCLE = """
    WITH relations AS (
        SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'moleculeflow'
    ), objects AS (
        SELECT jsonb_build_array('relation', c.relname, c.relkind, c.relpersistence,
            c.relrowsecurity, c.relforcerowsecurity, c.relispartition) AS signature
        FROM relations c
        UNION ALL
        SELECT jsonb_build_array('column', c.relname, a.attnum, a.attname,
            format_type(a.atttypid, a.atttypmod), a.attnotnull, a.attidentity,
            a.attgenerated, pg_get_expr(d.adbin, d.adrelid))
        FROM relations c JOIN pg_attribute a ON a.attrelid = c.oid
        LEFT JOIN pg_attrdef d ON (d.adrelid, d.adnum) = (a.attrelid, a.attnum)
        WHERE a.attnum > 0 AND NOT a.attisdropped
        UNION ALL
        SELECT jsonb_build_array('constraint', c.relname, con.conname, con.convalidated,
            pg_get_constraintdef(con.oid))
        FROM relations c JOIN pg_constraint con ON con.conrelid = c.oid
        UNION ALL
        SELECT jsonb_build_array('index', c.relname, i.indisvalid, i.indisready,
            pg_get_indexdef(i.indexrelid))
        FROM relations c JOIN pg_index i ON i.indrelid = c.oid
        UNION ALL
        SELECT jsonb_build_array('trigger', c.relname, t.tgenabled,
            pg_get_triggerdef(t.oid))
        FROM relations c JOIN pg_trigger t ON t.tgrelid = c.oid WHERE NOT t.tgisinternal
        UNION ALL
        SELECT jsonb_build_array('rule', c.relname, pg_get_ruledef(r.oid))
        FROM relations c JOIN pg_rewrite r ON r.ev_class = c.oid
        UNION ALL
        SELECT jsonb_build_array('policy', c.relname, p.polname)
        FROM relations c JOIN pg_policy p ON p.polrelid = c.oid
        UNION ALL
        SELECT jsonb_build_array('inheritance', c.relname, h.inhparent::regclass::text)
        FROM relations c JOIN pg_inherits h ON h.inhrelid = c.oid
        UNION ALL
        SELECT jsonb_build_array('function', pg_get_functiondef(p.oid))
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'moleculeflow'
    )
    SELECT encode(sha256(convert_to(string_agg(signature::text, E'\n'
        ORDER BY signature::text COLLATE "C"), 'UTF8')), 'hex') FROM objects
"""
LIFECYCLE_STRUCTURE = "448607eced57f60ca4fbfc8f36f265679b31f40aa4d834b6dce37bdc34c26cc8"
INPUT_UPLOADS_STRUCTURE = (
    "fc4e1ae381b84e14ec2298dd8255d2a34539b4b930a995dc68541a640d96ead0"
)
JOB_QUERIES_STRUCTURE = (
    "b7265db9062cd53c5406b71cd8d2242800dc8406f50bc40b90e33336a1a8b20d"
)
WORKER_CLAIMS_STRUCTURE = (
    "ee27fba7db43f0a61e70e90f436ea1917eb166e693c461fdf179ddcacf3ba74b"
)
LEASE_RENEWAL_STRUCTURE = (
    "f67bde7530027574fbfac1b9fa46654cd0ce5589604d93fdf425581d80f46156"
)
RESULT_PUBLICATION_STRUCTURE = (
    "96ef393a3005f611cbee2a05630ded1ef25f3791c384c3c09a9d2c913aeff283"
)
RETENTION_STRUCTURE = "352d9cccbf4385d45872eea3e96872b76b3b58dc4337e16b69d7ccbed3271cc6"
READ_WORKER_PRIVILEGES = """
    WITH worker AS (
        SELECT oid FROM pg_roles WHERE rolname = 'moleculeflow_worker_api'
          AND NOT (rolsuper OR rolcreaterole OR rolcreatedb
                   OR rolreplication OR rolbypassrls)
    ), app AS (
        SELECT oid, nspacl FROM pg_namespace WHERE nspname = 'moleculeflow'
    ), meta AS (
        SELECT oid, nspacl FROM pg_namespace WHERE nspname = 'moleculeflow_meta'
    ), routines AS (
        SELECT p.*, p.proname IN ('register_worker', 'claim_worker',
            'renew_attempt', 'commit_result', 'confirm_cleanup') AS exposed
        FROM pg_proc p JOIN app n ON n.oid = p.pronamespace
        WHERE p.proname IN ('register_worker', 'claim_worker', 'worker_guard',
            'worker_time', 'worker_resources_fit', 'worker_manifest_json',
            'worker_claim_response', 'renew_attempt',
            'published_result_json', 'commit_result', 'confirm_cleanup',
            'get_published_result', 'tenant_downloadable_artifact',
            'sweep_retention')
    ), app_tables AS (
        SELECT c.* FROM pg_class c JOIN app n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
    )
    SELECT w.oid <> j.relowner
        AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = w.oid)
        AND NOT EXISTS (
            SELECT FROM pg_roles login JOIN pg_roles target
              ON target.oid = login.oid OR pg_has_role(login.oid, target.oid, 'SET')
            WHERE login.rolcanlogin AND NOT login.rolsuper AND NOT target.rolsuper
              AND login.oid NOT IN (j.relowner, w.oid)
              AND (pg_has_role(target.oid, w.oid, 'USAGE')
                   OR pg_has_role(target.oid, j.relowner, 'USAGE'))
        )
        AND has_schema_privilege(w.oid, n.oid, 'USAGE')
        AND has_schema_privilege(w.oid, m.oid, 'USAGE')
        AND NOT has_schema_privilege(w.oid, n.oid, 'CREATE,USAGE WITH GRANT OPTION')
        AND NOT has_schema_privilege(w.oid, m.oid, 'CREATE,USAGE WITH GRANT OPTION')
        AND NOT EXISTS (
            SELECT FROM aclexplode(n.nspacl || m.nspacl) a WHERE a.grantee = 0
        )
        AND has_table_privilege(w.oid, l.oid, 'SELECT')
        AND NOT has_table_privilege(w.oid, l.oid,
            'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
        AND NOT has_table_privilege(w.oid, l.oid, 'SELECT WITH GRANT OPTION')
        AND NOT has_any_column_privilege(w.oid, l.oid,
            'INSERT,UPDATE,REFERENCES,SELECT WITH GRANT OPTION')
        AND NOT EXISTS (SELECT FROM aclexplode(l.relacl) a WHERE a.grantee = 0)
        AND NOT EXISTS (
            SELECT FROM app_tables c WHERE
                CASE WHEN c.relkind = 'S' THEN has_sequence_privilege(w.oid, c.oid,
                    'SELECT,USAGE,UPDATE')
                ELSE has_table_privilege(w.oid, c.oid,
                        'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
                    OR has_any_column_privilege(w.oid, c.oid,
                        'SELECT,INSERT,UPDATE,REFERENCES') END
        )
        AND NOT EXISTS (
            SELECT FROM app_tables c
            WHERE c.relname IN ('worker_slots', 'worker_sessions',
                'worker_pool_tenants', 'worker_models', 'attempts',
                'claim_receipts', 'claim_receipt_budget', 'claim_receipt_tombstones',
                'results',
                'result_outputs', 'cleanup_attestations')
              AND (c.relowner <> j.relowner OR EXISTS (
                  SELECT FROM aclexplode(c.relacl) a WHERE a.grantee <> c.relowner
              ) OR EXISTS (
                  SELECT FROM pg_attribute att, LATERAL aclexplode(att.attacl) a
                  WHERE att.attrelid = c.oid AND a.grantee <> c.relowner
              ))
        )
        AND (SELECT count(*) = 14 AND bool_and(
            p.proowner = j.relowner
            AND p.prosecdef = (p.exposed OR p.proname IN
                ('get_published_result', 'tenant_downloadable_artifact',
            'sweep_retention'))
            AND p.proconfig = ARRAY['search_path=pg_catalog']
            AND (SELECT count(*) = CASE WHEN p.exposed OR p.proname IN
                         ('get_published_result',
                          'tenant_downloadable_artifact',
                          'sweep_retention') THEN 2 ELSE 1 END
                 AND count(*) FILTER (WHERE a.grantee = p.proowner) = 1
                 AND count(*) FILTER (WHERE a.grantee = w.oid) = p.exposed::integer
                 AND count(*) FILTER (WHERE p.proname =
                         'tenant_downloadable_artifact' AND a.grantee =
                         (SELECT oid FROM pg_roles
                          WHERE rolname = 'moleculeflow_artifact'))
                     = (p.proname = 'tenant_downloadable_artifact')::integer
                 AND count(*) FILTER (WHERE p.proname =
                         'get_published_result' AND a.grantee =
                         (SELECT oid FROM pg_roles
                          WHERE rolname = 'moleculeflow_submission'))
                     = (p.proname = 'get_published_result')::integer
                 AND count(*) FILTER (WHERE p.proname =
                         'sweep_retention' AND a.grantee =
                         (SELECT oid FROM pg_roles
                          WHERE rolname = 'moleculeflow_reconciler'))
                     = (p.proname = 'sweep_retention')::integer
                 AND bool_and(a.grantor = p.proowner AND a.privilege_type = 'EXECUTE'
                              AND NOT a.is_grantable)
                 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a)
        ) FROM routines p)
        AND NOT EXISTS (
            SELECT FROM pg_proc p WHERE p.pronamespace IN (n.oid, m.oid)
              AND has_function_privilege(w.oid, p.oid, 'EXECUTE')
                    <> (p.oid IN (SELECT r.oid FROM routines r WHERE r.exposed))
        )
        AND NOT EXISTS (
            SELECT FROM pg_default_acl d, LATERAL aclexplode(d.defaclacl) a
            WHERE d.defaclrole = j.relowner AND d.defaclnamespace IN (0, n.oid, m.oid)
              AND d.defaclobjtype IN ('r', 'f', 'S', 'n') AND a.grantee <> d.defaclrole
        )
    FROM worker w CROSS JOIN app n CROSS JOIN meta m
    JOIN app_tables j ON j.relname = 'jobs'
    JOIN pg_class l ON l.relnamespace = m.oid AND l.relname = 'schema_migrations'
"""
READ_JOB_QUERY_PRIVILEGES = """
    SELECT p.proowner = j.relowner AND p.proowner = e.relowner
        AND p.proowner = k.relowner
        AND p.proowner <> submission.oid
        AND (
            SELECT count(*) = 2
                AND count(*) FILTER (WHERE a.grantee = p.proowner) = 1
                AND count(*) FILTER (WHERE a.grantee = submission.oid) = 1
                AND bool_and(a.grantor = p.proowner AND a.privilege_type = 'EXECUTE'
                             AND NOT a.is_grantable)
            FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
        )
        AND NOT has_function_privilege('moleculeflow_artifact', p.oid, 'EXECUTE')
        AND NOT has_function_privilege('moleculeflow_reconciler', p.oid, 'EXECUTE')
        AND NOT has_function_privilege('moleculeflow_readiness', p.oid, 'EXECUTE')
        AND NOT EXISTS (
            SELECT 1 FROM pg_roles login
            JOIN pg_roles target
              ON target.oid = login.oid OR pg_has_role(login.oid, target.oid, 'SET')
            WHERE login.rolcanlogin AND NOT login.rolsuper AND NOT target.rolsuper
              AND login.oid NOT IN (p.proowner, submission.oid)
              AND (pg_has_role(target.oid, submission.oid, 'USAGE')
                   OR pg_has_role(target.oid, p.proowner, 'USAGE'))
        )
        AND NOT EXISTS (
            SELECT 1 FROM pg_roles r
            WHERE r.rolname IN ('moleculeflow_submission', 'moleculeflow_artifact',
                               'moleculeflow_reconciler', 'moleculeflow_readiness')
              AND has_any_column_privilege(r.oid, j.oid, 'UPDATE')
        )
        AND has_column_privilege('moleculeflow_submission', t.oid, 'id', 'SELECT')
        AND has_column_privilege('moleculeflow_submission', t.oid, 'active', 'SELECT')
    FROM pg_namespace n
    JOIN pg_proc p ON p.pronamespace = n.oid AND p.proname = 'cancel_queued_job'
      AND p.prokind = 'f' AND p.pronargs = 2
      AND p.proargtypes[0] = 'uuid'::regtype AND p.proargtypes[1] = 'uuid'::regtype
    JOIN pg_roles submission ON submission.rolname = 'moleculeflow_submission'
    JOIN pg_class j ON j.relnamespace = n.oid AND j.relname = 'jobs'
    JOIN pg_class e ON e.relnamespace = n.oid AND e.relname = 'events'
    JOIN pg_class k ON k.relnamespace = n.oid AND k.relname = 'submission_keys'
    JOIN pg_class t ON t.relnamespace = n.oid AND t.relname = 'tenants'
    WHERE n.nspname = 'moleculeflow'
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


def _execute_lifecycle(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def _execute_input_uploads(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def _execute_job_queries(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def _execute_worker_claims(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def _execute_lease_renewal(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def _execute_result_publication(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def _execute_retention(
    connection: psycopg.Connection[tuple[object, ...]], script: str
) -> None:
    connection.execute(script)


def validate_structure(structure: tuple[object, ...] | None) -> None:
    if structure != EXPECTED_STRUCTURE:
        raise MigrationError("migration ledger missing or schema mismatch")


def validate_history(
    history: list[tuple[object, ...]], *, allow_prefix: bool = False
) -> None:
    if not history:
        raise MigrationError("bootstrap record missing")
    expected = SUPPORTED[: len(history)] if allow_prefix else SUPPORTED
    if [row[0] for row in history] != [version for version, _ in expected]:
        raise MigrationError("unsupported migration versions")
    if history != expected:
        raise MigrationError("migration checksum mismatch")


def validate_lifecycle(structure: tuple[object, ...] | None, version: int) -> None:
    expected = (
        LIFECYCLE_STRUCTURE,
        INPUT_UPLOADS_STRUCTURE,
        JOB_QUERIES_STRUCTURE,
        WORKER_CLAIMS_STRUCTURE,
        LEASE_RENEWAL_STRUCTURE,
        RESULT_PUBLICATION_STRUCTURE,
        RETENTION_STRUCTURE,
    )[version - 1]
    if structure != (expected,):
        raise MigrationError("lifecycle schema missing or schema mismatch")


def validate_job_query_privileges(privileges: tuple[object, ...] | None) -> None:
    if privileges != (True,):
        raise MigrationError("job query privileges differ from the supported schema")


def validate_worker_privileges(privileges: tuple[object, ...] | None) -> None:
    if privileges != (True,):
        raise MigrationError("worker privileges differ from the supported schema")


async def validate_current(
    connection: psycopg.AsyncConnection[tuple[object, ...]],
) -> None:
    # The caller holds the shared migration lock and bounds statement/lock waits.
    structure = await connection.execute(READ_STRUCTURE)
    validate_structure(await structure.fetchone())
    await connection.execute(LOCK_LEDGER)
    structure = await connection.execute(READ_STRUCTURE)
    validate_structure(await structure.fetchone())
    history = await connection.execute(READ_LEDGER)
    validate_history(await history.fetchall())
    lifecycle = await connection.execute(READ_LIFECYCLE)
    validate_lifecycle(await lifecycle.fetchone(), SUPPORTED[-1][0])
    privileges = await connection.execute(READ_JOB_QUERY_PRIVILEGES)
    validate_job_query_privileges(await privileges.fetchone())
    worker_privileges = await connection.execute(READ_WORKER_PRIVILEGES)
    validate_worker_privileges(await worker_privileges.fetchone())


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
    """Advance one validated migration at a time, reacquiring the lock after commit."""
    scripts = []
    for path, (_, digest) in zip(
        (
            BOOTSTRAP_PATH,
            LIFECYCLE_PATH,
            INPUT_UPLOADS_PATH,
            JOB_QUERIES_PATH,
            WORKER_CLAIMS_PATH,
            LEASE_RENEWAL_PATH,
            RESULT_PUBLICATION_PATH,
            RETENTION_PATH,
        ),
        SUPPORTED,
        strict=True,
    ):
        contents = path.read_bytes()
        if sha256(contents).hexdigest() != digest:
            raise MigrationError(
                f"shipped {path.name} SQL differs from the supported checksum"
            )
        scripts.append(contents.decode("utf-8"))
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise MigrationError("migration requires an idle connection")
    applied = False
    while True:
        with connection.transaction():
            connection.execute(
                "SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE"
            )
            connection.execute("SET LOCAL search_path = pg_catalog")
            connection.execute("SET LOCAL lock_timeout = '10s'")
            connection.execute("SET LOCAL statement_timeout = '12s'")
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
            if connection.execute(HAS_SCHEMA).fetchone() == (True,):
                validate_structure(connection.execute(READ_STRUCTURE).fetchone())
                connection.execute(LOCK_LEDGER)
                validate_structure(connection.execute(READ_STRUCTURE).fetchone())
                history = connection.execute(READ_LEDGER).fetchall()
                validate_history(history, allow_prefix=True)
                next_version = len(history)
                if next_version > 1:
                    validate_lifecycle(
                        connection.execute(READ_LIFECYCLE).fetchone(), next_version - 1
                    )
                if next_version > 3:
                    validate_job_query_privileges(
                        connection.execute(READ_JOB_QUERY_PRIVILEGES).fetchone()
                    )
                if next_version == len(SUPPORTED):
                    validate_worker_privileges(
                        connection.execute(READ_WORKER_PRIVILEGES).fetchone()
                    )
                    return applied
                if next_version == 1:
                    if connection.execute(HAS_LIFECYCLE).fetchone() == (True,):
                        raise MigrationError(
                            "database contains untracked lifecycle objects"
                        )
                    _execute_lifecycle(connection, scripts[1])
                elif next_version == 2:
                    _execute_input_uploads(connection, scripts[2])
                elif next_version == 3:
                    _execute_job_queries(connection, scripts[3])
                elif next_version == 4:
                    _execute_worker_claims(connection, scripts[4])
                elif next_version == 5:
                    _execute_lease_renewal(connection, scripts[5])
                elif next_version == 6:
                    _execute_result_publication(connection, scripts[6])
                else:
                    _execute_retention(connection, scripts[7])
                version, digest = SUPPORTED[next_version]
                validate_lifecycle(
                    connection.execute(READ_LIFECYCLE).fetchone(), version
                )
                if version == 3:
                    validate_job_query_privileges(
                        connection.execute(READ_JOB_QUERY_PRIVILEGES).fetchone()
                    )
                if version == 7:
                    validate_worker_privileges(
                        connection.execute(READ_WORKER_PRIVILEGES).fetchone()
                    )
            else:
                if _has_untracked_objects(connection):
                    raise MigrationError(
                        "database contains untracked objects before bootstrap"
                    )
                _execute_bootstrap(connection, scripts[0])
                version, digest = SUPPORTED[0]
            connection.execute(
                "INSERT INTO moleculeflow_meta.schema_migrations"
                " (version, checksum_sha256) VALUES (%s, %s)",
                (version, digest),
            )
            applied = True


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
    print(
        "Migrations through 007 applied." if applied else "Migrations already applied."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
