"""Regression fixtures for the opt-in Git hook boundary."""

from __future__ import annotations

import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT = Path(__file__).resolve().parents[2]
RELEASE = b"12fc528bbfd69c5b811a7793917bb8669c2eab01"
BASH = r"C:\Program Files\Git\bin\bash.exe" if os.name == "nt" else "bash"
ZERO = b"0" * 40
MIGRATION = "MoleculeFlow/migrations/003_job_queries.sql"


def git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *args], input=data, capture_output=True, check=True
    ).stdout.strip()


def shell(
    root: Path, *args: str, data: bytes = b"", env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [BASH, "MoleculeFlow/scripts/check_git_hook.sh", *args],
        cwd=root,
        input=data,
        env=env,
        capture_output=True,
        check=False,
    )


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, bytes]:
    root = tmp_path / "checkout"
    root.mkdir()
    fixture_config = tmp_path / "global.gitconfig"
    fixture_config.touch()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(fixture_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_NO_REPLACE_OBJECTS", raising=False)
    git(root, "init", "-q")
    git(root, "config", "user.name", "MoleculeFlow fixture")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "core.fileMode", "false")
    migrations = root / "MoleculeFlow/migrations"
    migrations.mkdir(parents=True)
    for name in (
        "000_bootstrap",
        "001_lifecycle",
        "002_input_uploads",
        "003_job_queries",
    ):
        (migrations / f"{name}.sql").write_text("-- fixture\n", encoding="utf-8")
    git(root, "add", "MoleculeFlow/migrations")
    git(root, "commit", "-qm", "accepted")
    base = git(root, "rev-parse", "HEAD")

    scripts = root / "MoleculeFlow/scripts"
    scripts.mkdir()
    original = (PROJECT / "scripts/check_git_hook.sh").read_bytes()
    (scripts / "check_git_hook.sh").write_bytes(original.replace(RELEASE, base))
    manager = PROJECT / "scripts/manage_git_hooks.py"
    if manager.exists():
        shutil.copyfile(manager, scripts / manager.name)
    shutil.copyfile(PROJECT / "pyproject.toml", root / "MoleculeFlow/pyproject.toml")
    shutil.copyfile(PROJECT.parent / "lefthook.yml", root / "lefthook.yml")
    git(root, "add", ".")
    git(root, "commit", "-qm", "tooling")
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", sys.prefix)
    return root, base


def output(result: subprocess.CompletedProcess[bytes]) -> bytes:
    return result.stdout + result.stderr


def record(
    oid: bytes, remote: bytes = b"refs/heads/fixture", local: bytes = b"HEAD"
) -> bytes:
    return b" ".join((local, oid, remote, ZERO)) + b"\n"


def pinned_lefthook() -> str:
    value = os.environ.get("MOLECULEFLOW_TEST_LEFTHOOK")
    if value is None:
        pytest.skip(
            "set MOLECULEFLOW_TEST_LEFTHOOK to run the pinned-binary integration cases"
        )
    return Path(value).resolve(strict=True).as_posix()


def directory_link(path: Path, target: Path) -> None:
    if os.name == "nt":
        link, dest = (str(p).replace("'", "''") for p in (path, target))
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                f"New-Item -ItemType Junction -Path '{link}' "
                + f"-Target '{dest}' | Out-Null",
            ],
            check=True,
        )
    else:
        path.symlink_to(target, target_is_directory=True)


def unlink_directory(path: Path) -> None:
    if os.name == "nt":
        path.rmdir()
    else:
        path.unlink()


@pytest.mark.parametrize("relative", [".git/hooks", ".git"])
def test_redirected_hook_directory(repo: tuple[Path, bytes], relative: str) -> None:
    binary = pinned_lefthook()
    root, _ = repo
    foreign = root.parent / "other checkout"
    foreign.mkdir()
    git(foreign, "init", "-q")
    hooks = foreign / ".git/hooks"
    sentinel = hooks / "commit-msg"
    sentinel.write_bytes(b"unrelated\n")
    path = root / relative
    prior = path.with_name(path.name + "-original")
    installed = shell(root, "install", binary)
    assert installed.returncode == 0, output(installed)
    own = root / ".git/hooks"
    before = {
        entry.name: entry.read_bytes() for entry in own.iterdir() if entry.is_file()
    }
    for name in ("pre-commit", "pre-push"):
        (hooks / name).write_bytes(before[name])
        (hooks / name).chmod(0o755)
    foreign_before = {
        entry.name: entry.read_bytes() for entry in hooks.iterdir() if entry.is_file()
    }
    path.rename(prior)
    directory_link(path, foreign / relative)
    try:
        absolute = git(
            root, "rev-parse", "--path-format=absolute", "--git-path", "hooks"
        )
        lexical = git(
            root, "rev-parse", "--path-format=relative", "--git-path", "hooks"
        )
        for action in ("install", "uninstall"):
            result = shell(root, action, binary)
            assert result.returncode == 1, (lexical, absolute, output(result))
            assert b"redirect" in output(result).lower(), output(result)
            assert {
                entry.name: entry.read_bytes()
                for entry in hooks.iterdir()
                if entry.is_file()
            } == foreign_before
    finally:
        unlink_directory(path)
        prior.rename(path)
    assert {
        entry.name: entry.read_bytes() for entry in own.iterdir() if entry.is_file()
    } == before


def test_historical_checkout_without_configuration(repo: tuple[Path, bytes]) -> None:
    root, base = repo
    result = shell(root, "install", pinned_lefthook())
    assert result.returncode == 0, output(result)
    git(root, "switch", "--detach", base.decode())
    assert not (root / "lefthook.yml").exists()
    for incoming in (
        b"",
        record(base),
        record(base, b"refs/tags/fixture"),
        record(ZERO, local=b"(delete)"),
        record(base) * 2,
    ):
        source = root.parent / "push-input"
        source.write_bytes(incoming)
        result = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "hook",
                "run",
                f"--to-stdin={source}",
                "pre-push",
                "--",
                "origin",
                "https://example.invalid/moleculeflow",
            ],
            capture_output=True,
            check=False,
        )
        assert result.returncode == 1 and b"Missing lefthook.yml" in output(result), (
            output(result)
        )


@pytest.mark.parametrize("change", ["content", "mode"])
def test_protected_tree_objects_ignore_git_replacements(
    repo: tuple[Path, bytes], change: str
) -> None:
    root, base = repo
    if change == "content":
        (root / MIGRATION).write_text("-- changed\n", encoding="utf-8")
        git(root, "add", MIGRATION)
    else:
        git(root, "update-index", "--chmod=+x", MIGRATION)
    git(root, "commit", "-qm", "modified fixture")
    changed = git(root, "rev-parse", "HEAD")
    git(root, "replace", changed.decode(), base.decode())
    assert git(root, "ls-tree", changed.decode(), "--", MIGRATION) == git(
        root, "ls-tree", base.decode(), "--", MIGRATION
    )
    assert git(
        root, "--no-replace-objects", "ls-tree", changed.decode(), "--", MIGRATION
    ) != git(root, "--no-replace-objects", "ls-tree", base.decode(), "--", MIGRATION)
    status_before = git(root, "--no-optional-locks", "status", "--porcelain")
    index_before = (root / ".git/index").read_bytes()
    result = shell(root, "pre-push", data=record(base) + record(changed))
    assert result.returncode == 1 and b"Accepted migration differs" in output(result), (
        output(result)
    )
    assert index_before == (root / ".git/index").read_bytes()
    assert status_before == git(root, "--no-optional-locks", "status", "--porcelain")


@pytest.mark.parametrize(
    "incoming",
    [
        b"\n",
        b"HEAD abc\n",
        record(ZERO).replace(b"refs/heads", b"tags"),
        record(b"a" * 39, b"refs/tags/fixture"),
        record(b"a" * 40, b"refs/tags/bad..name"),
        record(b"a" * 40, b"refs/tags/fixture").rstrip(b"\n"),
        record(b"a" * 40, b"refs/tags/fixture").replace(b"HEAD", b"HE\x00AD"),
        record(b"a" * 40, b"refs/tags/fixture").replace(b"\n", b" extra\n"),
        record(b"a" * 40, local=b"(delete)"),
        record(ZERO, b"refs/tags/fixture"),
    ],
)
def test_malformed_push_input(repo: tuple[Path, bytes], incoming: bytes) -> None:
    result = shell(repo[0], "pre-push", data=incoming)
    assert result.returncode == 1 and b"Malformed pre-push ref record" in output(
        result
    ), output(result)


def test_empty_tags_and_deletion_need_no_environment(repo: tuple[Path, bytes]) -> None:
    root, base = repo
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(root / "missing environment")}
    incoming = record(base, b"refs/tags/fixture") + record(ZERO, local=b"(delete)")
    for data in (b"", incoming):
        assert shell(root, "pre-push", data=data, env=env).returncode == 0


def test_hook_does_not_bootstrap_environment(repo: tuple[Path, bytes]) -> None:
    root, _ = repo
    env = dict(os.environ)
    env.pop("UV_PROJECT_ENVIRONMENT")
    path = root / "MoleculeFlow/example.py"
    path.write_text("value = 1\n", encoding="utf-8")
    git(root, "add", "MoleculeFlow/example.py")
    index = (root / ".git/index").read_bytes()
    result = shell(root, "pre-commit", env=env)
    assert result.returncode == 1 and b"approved existing Python environment" in output(
        result
    ), output(result)
    assert not (root / "MoleculeFlow/.venv").exists()
    assert (root / ".git/index").read_bytes() == index


@pytest.fixture
def manage() -> dict[str, Any]:
    return runpy.run_path(str(PROJECT / "scripts/manage_git_hooks.py"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable mode")
def test_existing_owned_hook_must_be_executable(
    tmp_path: Path, manage: dict[str, Any]
) -> None:
    target = tmp_path / "pre-push"
    target.write_bytes(b"owned\n")
    target.chmod(0o644)
    with pytest.raises(ValueError, match="executable"):
        manage["update_hooks"](tmp_path, {target.name: b"owned\n"}, "install")
    assert target.stat().st_mode & 0o111 == 0


def test_hard_link_is_not_owned(tmp_path: Path, manage: dict[str, Any]) -> None:
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    external = tmp_path / "other-hook"
    external.write_bytes(b"owned\n")
    external.chmod(0o755)
    os.link(external, hooks / "pre-push")
    with pytest.raises(ValueError, match="link"):
        manage["update_hooks"](hooks, {"pre-push": b"owned\n"}, "uninstall")
    assert (hooks / "pre-push").stat().st_nlink == 2


@pytest.mark.parametrize("action", ["install", "uninstall"])
def test_partial_failure_reports_remaining_hooks(
    tmp_path: Path, manage: dict[str, Any], monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    launchers = {"pre-commit": b"commit\n", "pre-push": b"push\n"}
    unrelated = tmp_path / "commit-msg"
    unrelated.write_bytes(b"unrelated")
    update = manage["update_hooks"]
    if action == "uninstall":
        update(tmp_path, launchers, "install")

    actual_link, actual_unlink = os.link, os.unlink

    def failing_link(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst).name == "pre-push":
            raise PermissionError("injected publication failure")
        actual_link(src, dst, *args, **kwargs)

    def failing_unlink(path: Any, *args: Any, **kwargs: Any) -> None:
        name = Path(path).name
        if name == ("pre-push" if action == "uninstall" else "pre-commit"):
            if not str(Path(path).parent.name).startswith("moleculeflow-"):
                raise PermissionError("injected removal failure")
        actual_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        if action == "install":
            patch.setattr(os, "link", failing_link)
        patch.setattr(os, "unlink", failing_unlink)
        with pytest.raises(OSError, match=r"Remaining hooks: pre-commit=.*pre-push="):
            update(tmp_path, launchers, action)

    expected_remaining = "pre-commit" if action == "install" else "pre-push"
    for name, content in launchers.items():
        target = tmp_path / name
        assert target.exists() == (name == expected_remaining)
        if target.exists():
            assert target.read_bytes() == content
    update(tmp_path, launchers, "uninstall")
    assert unrelated.read_bytes() == b"unrelated"


@pytest.mark.parametrize("swap_parent", [False, True])
def test_directory_swap_cannot_redirect_publication(
    tmp_path: Path,
    manage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    swap_parent: bool,
) -> None:
    checkout = tmp_path / "checkout"
    hooks = checkout / "hooks"
    hooks.mkdir(parents=True)
    moved = tmp_path / "original directory"
    other = tmp_path / "other checkout"
    foreign = other / "hooks"
    foreign.mkdir(parents=True)
    moved_entry = checkout if swap_parent else hooks
    redirect = other if swap_parent else foreign
    (foreign / "commit-msg").write_bytes(b"unrelated")
    launchers = {"pre-commit": b"fixture launcher\n"}
    actual_link = os.link
    attempted = False

    def try_swap(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal attempted
        attempted = True
        if os.name == "nt":
            with pytest.raises(OSError):
                moved_entry.rename(moved)
        else:
            moved_entry.rename(moved)
            moved_entry.symlink_to(redirect, target_is_directory=True)
        actual_link(src, dst, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", try_swap)
        if os.name == "nt":
            manage["update_hooks"](hooks, launchers, "install")
        else:
            with pytest.raises(OSError, match="moved or redirected"):
                manage["update_hooks"](hooks, launchers, "install")
    assert attempted
    assert [item.name for item in foreign.iterdir()] == ["commit-msg"]
    assert (foreign / "commit-msg").read_bytes() == b"unrelated"
    if os.name == "nt":
        assert (hooks / "pre-commit").read_bytes() == launchers["pre-commit"]
        manage["update_hooks"](hooks, launchers, "uninstall")
    else:
        assert not list((moved / "hooks" if swap_parent else moved).iterdir())
