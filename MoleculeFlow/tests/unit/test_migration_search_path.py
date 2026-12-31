import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.m2

PROJECT = Path(__file__).resolve().parents[2]
MIGRATIONS = PROJECT / "migrations"

CREATE_ROUTINE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(FUNCTION|PROCEDURE)\s+"
    r"([\w.\"]+)\s*\(",
    re.IGNORECASE,
)
ALTER_ROUTINE = re.compile(
    r"ALTER\s+(FUNCTION|PROCEDURE|ROUTINE)\s+([\w.\"]+)(?:\s*\()?",
    re.IGNORECASE,
)
SEARCH_PATH_VALUE = re.compile(
    r'SET\s+"?search_path"?\s*(?:(?:=|TO)\s*([^;]+?)|(FROM\s+CURRENT))'
    r"(?=\s+(?:LANGUAGE|SECURITY|"
    r"IMMUTABLE|STABLE|VOLATILE|STRICT|CALLED|RETURNS|COST|ROWS|PARALLEL|"
    r"LEAKPROOF|SUPPORT|TRANSFORM|SET|AS)\b|$)",
    re.IGNORECASE | re.DOTALL,
)
DOLLAR_TAG = re.compile(r"\$[A-Za-z_][\w]*\$|\$\$")


def strip_comments(sql: str) -> str:
    """Remove -- and /* */ comments, respecting strings and dollar quotes.

    A commented-out pin must not satisfy the check, so comments are
    removed before any parsing. Single-quoted strings ('' escape),
    double-quoted identifiers, and dollar-quoted bodies are copied
    verbatim so comment markers inside them are preserved. PostgreSQL
    block comments nest; the depth counter mirrors that.
    """
    out: list[str] = []
    index = 0
    while index < len(sql):
        char = sql[index]
        pair = sql[index : index + 2]
        if pair == "--":
            end = sql.find("\n", index)
            index = len(sql) if end == -1 else end
            out.append(" ")
        elif pair == "/*":
            depth = 1
            index += 2
            while index < len(sql) and depth:
                if sql[index : index + 2] == "/*":
                    depth += 1
                    index += 2
                elif sql[index : index + 2] == "*/":
                    depth -= 1
                    index += 2
                else:
                    if sql[index] == "\n":
                        out.append("\n")
                    index += 1
            out.append(" ")
        elif char in "'\"":
            end = index + 1
            while end < len(sql):
                if sql[end] == char:
                    if sql[end + 1 : end + 2] == char:
                        end += 2
                        continue
                    end += 1
                    break
                end += 1
            out.append(sql[index:end])
            index = end
        elif char == "$" and (tag := DOLLAR_TAG.match(sql, index)):
            end = sql.find(tag.group(0), tag.end())
            end = len(sql) if end == -1 else end + len(tag.group(0))
            out.append(sql[index:end])
            index = end
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _quoted_end(sql: str, start: int) -> int:
    """Index just past the single-quoted string opening at start."""
    index = start + 1
    while index < len(sql):
        if sql[index] == "'":
            if sql[index + 1 : index + 2] == "'":
                index += 2
                continue
            return index + 1
        index += 1
    return len(sql)


def routine_statements(sql: str) -> list[tuple[str, str, str, str]]:
    """Return (kind, name, header, post_body) per CREATE FUNCTION/PROCEDURE.

    The header runs from CREATE to the body delimiter (AS $tag$ / AS '...');
    post_body is everything between the end of the body and the terminating
    semicolon. PostgreSQL permits routine options after the body and
    applies the last SET, so the whole statement must be inspected: a
    post-body SET search_path can silently override the header pin. The
    body itself is excluded, so SET statements inside it are not mistaken
    for routine options. The golden pattern pins search_path in the
    header only, where reviewers and this check can see it.
    """
    statements = []
    for match in CREATE_ROUTINE.finditer(sql):
        tail_start = match.end() - 1
        body = re.search(r"\bAS\s+(\$[\w]*\$|')", sql[tail_start:], re.IGNORECASE)
        if body is None:
            end = sql.find(";", match.start())
            end = len(sql) if end == -1 else end
            statements.append(
                (match.group(1).upper(), match.group(2), sql[match.start() : end], "")
            )
            continue
        header = sql[match.start() : tail_start + body.start()]
        delimiter = body.group(1)
        body_start = tail_start + body.start(1)
        if delimiter == "'":
            body_end = _quoted_end(sql, body_start)
            # C functions: AS 'object_file', 'link_symbol'.
            rest = re.match(r"\s*,\s*'", sql[body_end:])
            if rest:
                body_end = _quoted_end(sql, body_end + rest.end() - 1)
        else:
            closing = sql.find(delimiter, body_start + len(delimiter))
            body_end = len(sql) if closing == -1 else closing + len(delimiter)
        end = sql.find(";", body_end)
        end = len(sql) if end == -1 else end
        statements.append(
            (
                match.group(1).upper(),
                match.group(2),
                header,
                sql[body_end:end],
            )
        )
    return statements


def alter_statements(sql: str) -> list[tuple[str, str, str]]:
    """Return (kind, name, statement) for each ALTER FUNCTION/PROCEDURE/ROUTINE.

    PostgreSQL also accepts ALTER FUNCTION name without the argument
    list when the name is unambiguous, so the parenthesis is optional.
    """
    statements = []
    for match in ALTER_ROUTINE.finditer(sql):
        end = sql.find(";", match.end())
        end = len(sql) if end == -1 else end
        statements.append(
            (match.group(1).upper(), match.group(2), sql[match.start() : end])
        )
    return statements


def _pins(header: str) -> list[str]:
    return [
        re.sub(r"[\s'\"]", "", match.group(1) or match.group(2)).lower()
        for match in SEARCH_PATH_VALUE.finditer(header)
    ]


def _fix_hint() -> str:
    return (
        "Fix: add `SET search_path = pg_catalog` to the routine "
        "header and fully qualify application objects as "
        "moleculeflow.<name>."
    )


def violations(sql: str, source: str) -> list[str]:
    sql = strip_comments(sql)
    found = []
    for kind, name, header, post_body in routine_statements(sql):
        definer = re.search(
            r"\bSECURITY\s+DEFINER\b", header + post_body, re.IGNORECASE
        )
        pins = _pins(header)
        if _pins(post_body):
            # PostgreSQL permits options after the body and applies the
            # last SET, so a post-body pin overrides (or duplicates) the
            # header pin where reviewers do not look. Flag any SET
            # search_path outside the header, whatever its value.
            found.append(
                f"{source}: {kind} {name}: SET search_path after the "
                "function body; PostgreSQL permits options there and "
                "applies the last SET, so it can override the header "
                "pin invisibly. Fix: keep exactly one "
                "`SET search_path = pg_catalog` in the routine header "
                "and remove the post-body SET."
            )
            continue
        if len(pins) > 1:
            # PostgreSQL applies the last SET, so a duplicate makes the
            # effective value invisible to a reviewer reading the first.
            # Flagging duplicates outright is stricter than evaluating
            # last-wins and keeps exactly one visible pin per routine.
            found.append(
                f"{source}: {kind} {name}: duplicate SET search_path in "
                "header; PostgreSQL applies the last one, so the "
                "effective value is ambiguous to reviewers. "
                "Fix: keep exactly one `SET search_path = pg_catalog`."
            )
            continue
        if pins == ["pg_catalog"]:
            continue
        severity = (
            "SECURITY DEFINER routine without a pinned search_path runs "
            "with the caller's search_path under the owner's privileges "
            "(privilege-escalation vector)"
            if definer
            else "routine without a pinned search_path resolves names "
            "through the caller's search_path (non-deterministic, and "
            "unsafe if later made SECURITY DEFINER)"
        )
        found.append(f"{source}: {kind} {name}: {severity}. {_fix_hint()}")
    for kind, name, statement in alter_statements(sql):
        pins = _pins(statement)
        definer = re.search(r"\bSECURITY\s+DEFINER\b", statement, re.IGNORECASE)
        reset = re.search(
            r'\bRESET\s+"?(?:search_path|ALL)"?\b', statement, re.IGNORECASE
        )
        if reset:
            found.append(
                f"{source}: ALTER {kind} {name}: RESET removes the "
                "pinned search_path, re-exposing the routine to the "
                "caller's search_path. Fix: keep "
                "`SET search_path = pg_catalog`."
            )
        if len(pins) > 1:
            found.append(
                f"{source}: ALTER {kind} {name}: duplicate SET "
                "search_path; PostgreSQL applies the last one, so the "
                "effective value is ambiguous to reviewers. "
                "Fix: keep exactly one `SET search_path = pg_catalog`."
            )
        elif pins and pins != ["pg_catalog"]:
            found.append(
                f"{source}: ALTER {kind} {name}: SET search_path to "
                f"{pins[0]!r} unpins the routine from pg_catalog; names "
                "resolve through a caller-influenced path, which is a "
                "privilege-escalation vector for SECURITY DEFINER "
                "routines. Fix: `SET search_path = pg_catalog` only."
            )
        elif definer and not pins:
            found.append(
                f"{source}: ALTER {kind} {name}: SECURITY DEFINER "
                "without a pinned search_path in the same statement "
                "runs with the caller's search_path under the owner's "
                "privileges (privilege-escalation vector). "
                f"{_fix_hint()}"
            )
    return found


def test_every_migration_routine_pins_search_path() -> None:
    files = sorted(MIGRATIONS.glob("*.sql"))
    assert files, f"no migrations found under {MIGRATIONS}"
    total = 0
    problems: list[str] = []
    for path in files:
        sql = path.read_text(encoding="utf-8")
        total += len(routine_statements(strip_comments(sql)))
        problems.extend(violations(sql, f"migrations/{path.name}"))
    assert total > 0, "no routines parsed; parser or migrations layout changed"
    assert not problems, "\n".join(problems)


def test_seeded_defect_is_caught_with_root_cause_message() -> None:
    sql = (MIGRATIONS / "004_worker_claims.sql").read_text(encoding="utf-8")
    seeded = sql.replace(
        "SECURITY DEFINER SET search_path = pg_catalog",
        "SECURITY DEFINER",
        1,
    )
    assert seeded != sql
    problems = violations(seeded, "migrations/004_worker_claims.sql")
    assert len(problems) == 1
    assert "register_worker" in problems[0]
    assert "SECURITY DEFINER" in problems[0]
    assert "SET search_path = pg_catalog" in problems[0]


def test_commented_out_pin_does_not_satisfy_check() -> None:
    for comment in (
        "/* SET search_path = pg_catalog */",
        "-- SET search_path = pg_catalog\n",
        "/* outer /* nested */ SET search_path = pg_catalog */",
    ):
        sql = (
            "CREATE FUNCTION moleculeflow.f() RETURNS int LANGUAGE sql "
            f"SECURITY DEFINER {comment} AS $$ SELECT 1 $$;"
        )
        problems = violations(sql, "fixture.sql")
        assert len(problems) == 1, comment
        assert "SECURITY DEFINER" in problems[0]


def test_comment_markers_inside_body_and_strings_are_preserved() -> None:
    sql = (
        "CREATE FUNCTION moleculeflow.f() RETURNS text LANGUAGE sql "
        "SECURITY DEFINER SET search_path = pg_catalog AS $$ "
        "SELECT '-- not a comment /* neither is this */' $$;"
    )
    assert violations(sql, "fixture.sql") == []


def test_duplicate_search_path_pin_is_flagged() -> None:
    for header in (
        "SET search_path = pg_catalog SET search_path = public",
        "SET search_path = public SET search_path = pg_catalog",
        "SET search_path = pg_catalog SET search_path = pg_catalog",
    ):
        sql = (
            "CREATE FUNCTION moleculeflow.f() RETURNS int LANGUAGE sql "
            f"SECURITY DEFINER {header} AS $$ SELECT 1 $$;"
        )
        problems = violations(sql, "fixture.sql")
        assert len(problems) == 1, header
        assert "duplicate" in problems[0]


def test_alter_routine_bypasses_are_caught() -> None:
    bad = (
        "ALTER FUNCTION moleculeflow.f() SET search_path = public;",
        "ALTER FUNCTION moleculeflow.f() SET search_path FROM CURRENT;",
        "ALTER PROCEDURE moleculeflow.p() SECURITY DEFINER;",
        "ALTER FUNCTION moleculeflow.f() RESET search_path;",
        "ALTER FUNCTION moleculeflow.f() /* SET search_path = pg_catalog */ "
        "SECURITY DEFINER;",
    )
    for sql in bad:
        problems = violations(sql, "fixture.sql")
        assert len(problems) == 1, sql
    good = (
        "ALTER FUNCTION moleculeflow.f() SECURITY DEFINER "
        "SET search_path = pg_catalog;",
        "ALTER FUNCTION moleculeflow.f() SET search_path = pg_catalog;",
        "ALTER FUNCTION moleculeflow.f() SECURITY INVOKER;",
    )
    for sql in good:
        assert violations(sql, "fixture.sql") == [], sql


def test_support_and_transform_terminate_pin_value() -> None:
    for clause in (
        "SUPPORT moleculeflow.helper",
        "TRANSFORM FOR TYPE int AS LANGUAGE sql",
    ):
        sql = (
            "CREATE FUNCTION moleculeflow.f() RETURNS int LANGUAGE sql "
            f"SECURITY DEFINER SET search_path = pg_catalog {clause} "
            "AS $$ SELECT 1 $$;"
        )
        assert violations(sql, "fixture.sql") == [], clause


def test_alter_routine_keyword_evasion_is_caught() -> None:
    for sql in (
        "ALTER ROUTINE moleculeflow.f() SET search_path = public;",
        "ALTER ROUTINE moleculeflow.f() SECURITY DEFINER;",
        "ALTER ROUTINE moleculeflow.f() RESET search_path;",
    ):
        problems = violations(sql, "fixture.sql")
        assert len(problems) == 1, sql
        assert "ALTER ROUTINE moleculeflow.f" in problems[0]
    good = "ALTER ROUTINE moleculeflow.f() SET search_path = pg_catalog;"
    assert violations(good, "fixture.sql") == []


def test_alter_without_argument_parens_evasion_is_caught() -> None:
    for sql in (
        "ALTER FUNCTION moleculeflow.f SET search_path = public;",
        "ALTER PROCEDURE moleculeflow.p SECURITY DEFINER;",
        "ALTER ROUTINE moleculeflow.f RESET search_path;",
    ):
        problems = violations(sql, "fixture.sql")
        assert len(problems) == 1, sql
    good = "ALTER FUNCTION moleculeflow.f SET search_path = pg_catalog;"
    assert violations(good, "fixture.sql") == []


def test_quoted_search_path_parameter_evasion_is_caught() -> None:
    for sql in (
        'ALTER FUNCTION moleculeflow.f() SET "search_path" = public;',
        'ALTER FUNCTION moleculeflow.f() RESET "search_path";',
        'ALTER ROUTINE moleculeflow.f SET "search_path" FROM CURRENT;',
    ):
        problems = violations(sql, "fixture.sql")
        assert len(problems) == 1, sql
    good = 'ALTER FUNCTION moleculeflow.f() SET "search_path" = pg_catalog;'
    assert violations(good, "fixture.sql") == []


def test_post_body_search_path_override_is_caught() -> None:
    # PostgreSQL permits options after the body and applies the last SET,
    # so each of these silently defeats or duplicates the header pin.
    bad = (
        # Codex review snippet: post-body public overrides header pin.
        "CREATE FUNCTION moleculeflow.f() RETURNS int LANGUAGE sql "
        "SECURITY DEFINER SET search_path = pg_catalog "
        "AS $$ SELECT 1 $$ SET search_path = public;",
        # Post-body duplicate, even with the correct value.
        "CREATE FUNCTION moleculeflow.f() RETURNS int LANGUAGE sql "
        "SECURITY DEFINER SET search_path = pg_catalog "
        "AS $$ SELECT 1 $$ SET search_path = pg_catalog;",
        # Pin only after the body: header-only convention still applies.
        "CREATE FUNCTION moleculeflow.f() RETURNS int LANGUAGE sql "
        "SECURITY DEFINER AS $$ SELECT 1 $$ "
        "SET search_path = pg_catalog;",
        # Same evasion with a single-quoted body.
        "CREATE FUNCTION moleculeflow.f() RETURNS int LANGUAGE sql "
        "SECURITY DEFINER SET search_path = pg_catalog "
        "AS 'SELECT 1' SET search_path = public;",
    )
    for sql in bad:
        problems = violations(sql, "fixture.sql")
        assert len(problems) == 1, sql
        assert "after the function body" in problems[0]
    # SET inside the body is runtime behaviour, not a routine option.
    good = (
        "CREATE FUNCTION moleculeflow.f() RETURNS void LANGUAGE plpgsql "
        "SECURITY DEFINER SET search_path = pg_catalog AS $$ "
        "BEGIN SET LOCAL search_path = public; END $$;"
    )
    assert violations(good, "fixture.sql") == []
