#!/usr/bin/env bash
set -euo pipefail

project="moleculeflow-t003-$(date +%s)-$$"
evidence=".tmp/$project"
mkdir -p "$evidence"
export MOLECULEFLOW_DB_PASSWORD="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
export MOLECULEFLOW_READINESS_PASSWORD="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
export MOLECULEFLOW_SUBMISSION_PASSWORD="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
export MOLECULEFLOW_ARTIFACT_PASSWORD="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
export MOLECULEFLOW_RECONCILER_PASSWORD="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
export MOLECULEFLOW_WORKER_API_PASSWORD="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
export MOLECULEFLOW_DB_PORT=0 MOLECULEFLOW_TEST_COMPOSE_PROJECT="$project"
compose=(docker compose -f deploy/compose.yaml -p "$project")

"${compose[@]}" config --quiet
docker version --format 'Docker engine {{.Server.Version}} on {{.Server.Os}}/{{.Server.Arch}}'
docker compose version
docker info --format 'docker CPUs={{.NCPU}} memory_bytes={{.MemTotal}} cgroup={{.CgroupVersion}}'
free -m
df -B1 -T /tmp | tee "$evidence/artifact-filesystem.txt"
if docker volume inspect "${project}_postgres_data" >/dev/null 2>&1; then
    printf 'Refusing to reuse existing volume %s\n' "${project}_postgres_data" >&2
    exit 1
fi

sampler=
passfile=
cleanup() {
    local result=$?
    trap - EXIT
    set +e
    if [[ -n "$sampler" ]]; then
        kill "$sampler" 2>/dev/null
        wait "$sampler" 2>/dev/null
    fi
    if [[ -n "$passfile" ]]; then
        rm -f -- "$passfile"
    fi
    "${compose[@]}" logs --no-color postgres >"$evidence/postgres.log" 2>&1
    "${compose[@]}" down
    local down_result=$?
    docker volume inspect --format 'retained volume {{.Name}}' "${project}_postgres_data"
    local volume_result=$?
    free -m
    printf 'Compose evidence %s (test exit %s, down exit %s, volume check exit %s)\n' \
        "$evidence" "$result" "$down_result" "$volume_result"
    (( result == 0 )) || exit "$result"
    (( down_result == 0 && volume_result == 0 ))
}
trap cleanup EXIT

"${compose[@]}" create postgres
container=$("${compose[@]}" ps -aq postgres)
docker inspect --format 'cpus={{.HostConfig.NanoCpus}} memory={{.HostConfig.Memory}} pids={{.HostConfig.PidsLimit}}' \
    "$container" | tee "$evidence/limits.txt"
# One-second pause plus the latency of each Docker stats snapshot.
(
    while true; do
        timestamp=$(date --utc +%FT%T.%3NZ)
        if sample=$(timeout 5s docker stats --no-stream --format '{{.MemUsage}}' "$container"); then
            printf '%s %s\n' "$timestamp" "$sample"
        fi
        sleep 1
    done
) >"$evidence/memory.txt" 2>"$evidence/memory-errors.txt" &
sampler=$!
"${compose[@]}" up -d --wait --wait-timeout 45 postgres
image=$("${compose[@]}" config --images)
docker image inspect --format '{{.Os}}/{{.Architecture}} {{json .RepoDigests}}' "$image"
"${compose[@]}" exec -T postgres psql --no-psqlrc -U moleculeflow_owner -d moleculeflow \
    -c 'SHOW server_version;' -c 'SHOW max_connections;' -c 'SHOW shared_buffers;'

port=$("${compose[@]}" port postgres 5432)
port=${port##*:}
passfile=$(mktemp)
printf '127.0.0.1:*:*:moleculeflow_owner:%s\n127.0.0.1:*:*:moleculeflow_readiness:%s\n127.0.0.1:*:*:moleculeflow_submission:%s\n127.0.0.1:*:*:moleculeflow_artifact:%s\n' \
    "$MOLECULEFLOW_DB_PASSWORD" "$MOLECULEFLOW_READINESS_PASSWORD" \
    "$MOLECULEFLOW_SUBMISSION_PASSWORD" "$MOLECULEFLOW_ARTIFACT_PASSWORD" >"$passfile"
printf '127.0.0.1:*:*:moleculeflow_reconciler:%s\n' "$MOLECULEFLOW_RECONCILER_PASSWORD" >>"$passfile"
printf '127.0.0.1:*:*:moleculeflow_worker_api:%s\n' "$MOLECULEFLOW_WORKER_API_PASSWORD" >>"$passfile"
unset PGPASSWORD
export PGPASSFILE="$passfile"
export MOLECULEFLOW_TEST_ADMIN_DSN="postgresql://moleculeflow_owner@127.0.0.1:$port/moleculeflow"
export MOLECULEFLOW_TEST_READER_DSN="postgresql://moleculeflow_readiness@127.0.0.1:$port/moleculeflow"
export MOLECULEFLOW_TEST_SUBMISSION_DSN="postgresql://moleculeflow_submission@127.0.0.1:$port/moleculeflow"
export MOLECULEFLOW_TEST_ARTIFACT_DSN="postgresql://moleculeflow_artifact@127.0.0.1:$port/moleculeflow"
export MOLECULEFLOW_TEST_RECONCILER_DSN="postgresql://moleculeflow_reconciler@127.0.0.1:$port/moleculeflow"
export MOLECULEFLOW_TEST_WORKER_DSN="postgresql://moleculeflow_worker_api@127.0.0.1:$port/moleculeflow"
timeout --kill-after=10s 180s uv run --no-sync pytest -s -ra \
    --junitxml=.tmp/check-results.xml "$@" | tee "$evidence/pytest.txt"
