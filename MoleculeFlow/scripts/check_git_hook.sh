#!/usr/bin/env bash
set -euo pipefail

run_uv() {
    uv run --offline --no-sync --no-python-downloads "$@"
}

check_staged() {
    git diff --cached --no-renames --name-only --diff-filter=ACMRT -z |
        while IFS= read -r -d '' path; do
            if [[ "$path" == MoleculeFlow/.env.example ]]; then
                continue
            fi
            case "/${path,,}/" in
                */.env/*|*/.env.*/*|*/.aws/*|*/.netrc/*|*/.mcp.json/*|*/.codex/*|*/.gemini/*|*.pem/|*.key/|*.p12/|*.pfx/)
                    printf 'Blocked sensitive staged path: %q\n' "$path" >&2
                    exit 1 ;;
            esac
            case "$path" in
                MoleculeFlow/*.py|MoleculeFlow/*.pyi)
                    (
                        cd MoleculeFlow
                        filename=${path#MoleculeFlow/}
                        git -C .. cat-file blob ":$path" |
                            run_uv ruff check --config pyproject.toml --no-cache --force-exclude --stdin-filename "$filename" -
                        if ! git -C .. cat-file blob ":$path" |
                            run_uv ruff format --config pyproject.toml --no-cache --check --force-exclude --stdin-filename "$filename" -; then
                            printf 'Ruff format verification failed for %q.\n' "$path" >&2
                            exit 1
                        fi
                    ) ;;
            esac
        done

    # The credential-path filter must run before Git can print offending lines.
    if ! git diff --cached --check >/dev/null; then
        printf '%s\n' 'Staged changes contain trailing whitespace or a conflict marker.' >&2
        return 1
    fi
}

check_push() {
    local release=12fc528bbfd69c5b811a7793917bb8669c2eab01
    local branch_update=0 local_ref local_oid remote_ref remote_oid cache_device

    while read -r local_ref local_oid remote_ref remote_oid; do
        [[ "$local_ref" != '(delete)' && "$remote_ref" == refs/heads/* ]] || continue
        branch_update=1

        if ! git cat-file -e "$release^{commit}"; then
            printf '%s\n' 'Accepted v0.2.0 commit is unavailable. Fetch the complete release history.' >&2
            return 1
        fi
        if ! git diff --quiet --no-ext-diff --no-textconv "$release" "$local_oid" -- \
            MoleculeFlow/migrations/000_bootstrap.sql \
            MoleculeFlow/migrations/001_lifecycle.sql \
            MoleculeFlow/migrations/002_input_uploads.sql \
            MoleculeFlow/migrations/003_job_queries.sql; then
            printf 'Accepted migration differs or could not be verified for %s.\n' "$remote_ref" >&2
            return 1
        fi
    done

    (( branch_update )) || return 0

    cd MoleculeFlow
    export PYTHONDONTWRITEBYTECODE=1
    case "$(uname -s)" in
        MINGW*|MSYS*) cache_device=nul ;;
        *) cache_device=/dev/null ;;
    esac
    run_uv mypy --platform linux --no-incremental --cache-dir "$cache_device"
    run_uv python -B scripts/validate_contracts.py
}

manage_hooks() {
    cd MoleculeFlow
    run_uv python -B - "$@" <<'PY'
import hashlib
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

# Fingerprints cover the entire stock v2.2.2 launcher after normalizing LF
# and replacing the two occurrences of the verified executable path.
RELEASES = {
    "linux": (
        "4fbf89eb7748c6aed84d833ee1a29edac48fae614468ca9a82896ec32f2800b6",
        {
            "pre-commit": "a71d22237b3e74fb42310400678b3f8182d9616622609922bcc796d357c94c5f",
            "pre-push": "0573ab752842812b15bd8b30aa70981d8dd89276fb2c1b5090cacd7cfa1926e6",
        },
    ),
    "win32": (
        "d45842ed8c7c3d8931f779a6d7eb819cdd12251bdf9ff447352c975d6fcb5b7f",
        {
            "pre-commit": "c0af04e28e683b2d27317f60889a33aa3626320ec18380141a3ff41aacc71170",
            "pre-push": "61055feae3278354de8fb62cedfe4119d7ea978c7a0de7cc1360aa6f7857da42",
        },
    ),
}

def git_path(flag):
    output = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", *flag], encoding="utf-8"
    )
    return Path(output.rstrip("\n"))

def checked_launchers(binary, fingerprints):
    # Isolate template generation from repository and user Git configuration.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GIT_", "LEFTHOOK_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    with tempfile.TemporaryDirectory(prefix="moleculeflow-lefthook-") as tmp:
        root = Path(tmp)
        subprocess.run(["git", "init", "-q", "--template="], cwd=root, env=env, check=True)
        (root / "lefthook.yml").write_text(
            "assert_lefthook_installed: true\nno_auto_install: true\n"
            "pre-commit: {}\npre-push: {}\n", encoding="utf-8", newline="\n",
        )
        subprocess.run(
            [str(binary), "install", *fingerprints],
            cwd=root, env=env, stdout=subprocess.DEVNULL, check=True,
        )
        launchers = {}
        binary_path = os.path.normcase(binary.as_posix())
        for name, fingerprint in fingerprints.items():
            launcher = (root / ".git/hooks" / name).read_text(encoding="utf-8")
            lines = []
            for line in launcher.splitlines():
                match = (re.fullmatch(r'  elif (.+) -h >/dev/null 2>&1', line)
                         or re.fullmatch(r'    (.+) "\$@"', line))
                if match:
                    rendered = [os.path.normcase(part.replace("\\", "/"))
                                for part in shlex.split(match[1])]
                    if rendered == [binary_path]:
                        line = line.replace(match[1], "@VERIFIED_BINARY@")
                lines.append(line)
            normalized = "\n".join(lines) + "\n"
            footer = f'call_lefthook run "{name}" "$@"\n'
            if (hashlib.sha256(normalized.encode()).hexdigest() != fingerprint
                    or not launcher.endswith(footer)):
                raise ValueError(f"Unknown Lefthook 2.2.2 launcher template for {name}")
            flags = " --force --no-stage-fixed" if name == "pre-commit" else " --force"
            launchers[name] = (
                launcher.removesuffix(footer)
                + "export GIT_OPTIONAL_LOCKS=0\n"
                + f"LEFTHOOK_BIN={shlex.quote(binary.as_posix())}\n"
                + f'call_lefthook run{flags} "{name}" "$@"\n'
            ).encode()
    return launchers

def update_hooks(hooks, launchers, action):
    # Serialize this procedure and publish complete files without replacing a path.
    if action == "uninstall" and not hooks.exists():
        return
    hooks.mkdir(exist_ok=True)
    lock = hooks / "moleculeflow-phase1.lock"
    lock.mkdir()
    try:
        present = set()
        for name, expected in launchers.items():
            path = hooks / name
            if path.is_symlink() or path.is_junction() or (
                path.exists() and (not path.is_file() or path.read_bytes() != expected)
            ):
                raise ValueError(f"Unrecognized existing hook: {path}. No hook was changed.")
            if path.exists():
                present.add(name)

        if action == "uninstall":
            for name in present:
                (hooks / name).unlink()
            return

        installed = []
        with tempfile.TemporaryDirectory(prefix="moleculeflow-", dir=hooks) as tmp:
            try:
                for name, data in launchers.items():
                    if name in present:
                        continue
                    staged = Path(tmp) / name
                    staged.write_bytes(data)
                    staged.chmod(0o755)
                    target = hooks / name
                    os.link(staged, target)
                    installed.append(target)
            except OSError:
                for target in installed:
                    if not target.is_symlink() and target.read_bytes() == launchers[target.name]:
                        target.unlink()
                raise
    finally:
        lock.rmdir()

try:
    action, supplied = sys.argv[1:]
    binary = Path(supplied).resolve(strict=True)
    if sys.platform not in RELEASES:
        raise ValueError("Use native Linux or Windows Git Bash with an approved binary")
    checksum, fingerprints = RELEASES[sys.platform]
    with binary.open("rb") as executable:
        if hashlib.file_digest(executable, "sha256").hexdigest() != checksum:
            raise ValueError("Lefthook binary does not match the approved 2.2.2 artifact")

    config = subprocess.run(["git", "config", "--get", "core.hooksPath"], capture_output=True)
    if config.returncode != 1:
        raise ValueError("Expected default core.hooksPath. Existing Git configuration was preserved.")
    if git_path(["--git-dir"]) != git_path(["--git-common-dir"]):
        raise ValueError("Use a standalone Git clone. Linked worktrees share their hooks.")
    hooks = git_path(["--git-path", "hooks"])
    if hooks.is_symlink() or hooks.is_junction() or (hooks.exists() and not hooks.is_dir()):
        raise ValueError("Expected a regular Git hooks directory")

    update_hooks(hooks, checked_launchers(binary, fingerprints), action)
    print(f"MoleculeFlow Lefthook {action} complete. Unrelated hooks were preserved.")
except (OSError, ValueError, subprocess.CalledProcessError) as error:
    raise SystemExit(f"MoleculeFlow hook setup: {error}")
PY
}

case "${1:-}" in
    install|uninstall)
        if (( $# != 2 )); then
            printf 'Usage: %s %s /path/to/lefthook\n' "$0" "$1" >&2
            exit 2
        fi
        manage_hooks "$@" ;;
    pre-commit) check_staged ;;
    pre-push) check_push ;;
    *) printf 'Usage: %s {install|uninstall|pre-commit|pre-push}\n' "$0" >&2; exit 2 ;;
esac
