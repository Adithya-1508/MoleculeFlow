#!/usr/bin/env bash
set -euo pipefail
export GIT_OPTIONAL_LOCKS=0 GIT_NO_REPLACE_OBJECTS=1 PYTHONDONTWRITEBYTECODE=1

require_environment() {
    local environment=${UV_PROJECT_ENVIRONMENT:-.venv} platform=linux
    case "$(uname -s)" in
        MINGW*|MSYS*)
            environment=$(cygpath -u "$environment")
            project_python="$environment/Scripts/python.exe"
            project_ruff="$environment/Scripts/ruff.exe"
            cache_device=nul
            platform=win32 ;;
        *)
            project_python="$environment/bin/python"
            project_ruff="$environment/bin/ruff"
            cache_device=/dev/null ;;
    esac
    if [[ ! -f "$environment/pyvenv.cfg" || ! -x "$project_python" ]] ||
        ! "$project_python" -I -B -c 'import sys; from os.path import samefile; raise SystemExit(not (sys.version_info[:3] == (3, 12, 13) and sys.platform == sys.argv[1] and sys.prefix != sys.base_prefix and samefile(sys.prefix, sys.argv[2])))' "$platform" "$environment" 2>/dev/null; then
        printf '%s\n' 'MoleculeFlow requires the approved existing Python environment (CPython 3.12.13). Run the locked bootstrap in the development guide or set UV_PROJECT_ENVIRONMENT to that environment.' >&2
        return 1
    fi
}

check_staged() {
    cd MoleculeFlow
    git -C .. diff --cached --no-renames --name-only --diff-filter=ACMRT -z |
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
                    if [[ -z ${project_python:-} ]]; then
                        require_environment
                        if [[ ! -x "$project_ruff" ]]; then
                            printf '%s\n' 'Ruff is missing from the approved environment. Run the locked bootstrap in the development guide.' >&2
                            exit 1
                        fi
                    fi
                    filename=${path#MoleculeFlow/}
                    git -C .. cat-file blob ":$path" |
                        "$project_ruff" check --config pyproject.toml --no-cache --force-exclude --stdin-filename "$filename" -
                    if ! git -C .. cat-file blob ":$path" |
                        "$project_ruff" format --config pyproject.toml --no-cache --check --force-exclude --stdin-filename "$filename" -; then
                        printf 'Ruff format verification failed for %q.\n' "$path" >&2
                        exit 1
                    fi ;;
            esac
        done

    # Discard Git output so whitespace checks cannot print staged contents.
    if ! git -C .. diff --cached --check >/dev/null; then
        printf '%s\n' 'Staged changes contain trailing whitespace or a conflict marker.' >&2
        return 1
    fi
}

malformed_ref() {
    printf '%s\n' 'Malformed pre-push ref record. Retry the push with Git.' >&2
    return 1
}

check_push() {
    local release=12fc528bbfd69c5b811a7793917bb8669c2eab01
    local input= line local_ref local_oid remote_ref remote_oid length zero
    local release_tree= outgoing_tree
    local pattern='^([^[:space:]]+) ([0-9a-f]+) ([^[:space:]]+) ([0-9a-f]+)$'
    local -a paths=(
        MoleculeFlow/migrations/000_bootstrap.sql
        MoleculeFlow/migrations/001_lifecycle.sql
        MoleculeFlow/migrations/002_input_uploads.sql
        MoleculeFlow/migrations/003_job_queries.sql
    ) release_entries

    # Read through EOF so Bash cannot silently drop NULs or a truncated line.
    if IFS= read -r -d '' input; then malformed_ref; return 1; fi
    [[ -n "$input" ]] || return 0
    if [[ "$input" != *$'\n' ]]; then malformed_ref; return 1; fi
    case "$(git rev-parse --show-object-format)" in
        sha1) length=40 ;;
        sha256) length=64 ;;
        *) malformed_ref; return 1 ;;
    esac
    printf -v zero "%0*d" "$length" 0

    while IFS= read -r line; do
        if [[ ! "$line" =~ $pattern ]]; then malformed_ref; return 1; fi
        local_ref=${BASH_REMATCH[1]} local_oid=${BASH_REMATCH[2]}
        remote_ref=${BASH_REMATCH[3]} remote_oid=${BASH_REMATCH[4]}
        if (( ${#local_oid} != length || ${#remote_oid} != length )) ||
            [[ "$remote_ref" != refs/* ]] || ! git check-ref-format "$remote_ref"; then
            malformed_ref; return 1
        fi
        if [[ "$local_ref" == '(delete)' ]]; then
            if [[ "$local_oid" != "$zero" ]]; then malformed_ref; return 1; fi
            continue
        fi
        if [[ "$local_oid" == "$zero" ]]; then malformed_ref; return 1; fi
        [[ "$remote_ref" == refs/heads/* ]] || continue

        if [[ -z "$release_tree" ]]; then
            if ! release_tree=$(git --no-replace-objects ls-tree --full-tree "$release^{commit}" -- "${paths[@]}" 2>/dev/null); then
                printf '%s\n' 'Accepted v0.2.0 commit is unavailable. Fetch the complete release history.' >&2
                return 1
            fi
            mapfile -t release_entries <<< "$release_tree"
            if (( ${#release_entries[@]} != ${#paths[@]} )); then
                printf '%s\n' 'Could not verify all four accepted migration entries.' >&2
                return 1
            fi
        fi
        if ! outgoing_tree=$(git --no-replace-objects ls-tree --full-tree "$local_oid^{commit}" -- "${paths[@]}") ||
            [[ "$outgoing_tree" != "$release_tree" ]]; then
            printf 'Accepted migration differs or could not be verified for %s.\n' "$remote_ref" >&2
            return 1
        fi
    done < <(printf '%s' "$input")

    [[ -n "$release_tree" ]] || return 0
    cd MoleculeFlow
    require_environment
    "$project_python" -B -m mypy --platform linux --no-incremental --cache-dir "$cache_device"
    "$project_python" -B scripts/validate_contracts.py
}

case "${1:-}" in
    install|uninstall)
        if (( $# != 2 )); then
            printf 'Usage: %s %s /path/to/lefthook\n' "$0" "$1" >&2
            exit 2
        fi
        cd MoleculeFlow
        require_environment
        "$project_python" -I -B scripts/manage_git_hooks.py "$@" ;;
    pre-commit) check_staged ;;
    pre-push) check_push ;;
    *) printf 'Usage: %s {install|uninstall|pre-commit|pre-push}\n' "$0" >&2; exit 2 ;;
esac
