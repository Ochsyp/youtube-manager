#!/usr/bin/env bash

# -------------------------------------------------------
# Image smoke test
#
# Checks one built image on one platform: the package imports, yt-dlp, deno and ffmpeg run, the
# web UI answers /health and serves its style, script and icons, and the worker finds its
# components, reaches its main loop under tini and stops on SIGTERM. It then stops a worker during a hanging lookup and a hanging download,
# with tests/fakes/yt_dlp_fake.py standing in for yt-dlp, so no call reaches YouTube. CI runs it
# for each architecture before anything is pushed.
# Usage: smoke-test-image.sh IMAGE [PLATFORM], such as ytm-smoke:arm64 linux/arm64.
# -------------------------------------------------------

set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
    echo "usage: $0 IMAGE [PLATFORM]" >&2
    exit 2
fi

IMAGE="$1"
PLATFORM="${2:-}"

# Seconds each wait below allows, SMOKE_TIMEOUT if set. Generous, because the arm64 image runs
# under QEMU in CI and starts many times slower; a container that exits fails its wait at once.
TIMEOUT="${SMOKE_TIMEOUT:-300}"

# Seconds a worker may take to stop during a hanging yt-dlp, SMOKE_STOP_LIMIT if set. It stops in
# a few seconds; the limit leaves room for a slow runner and stays under the 60 s grace period.
STOP_LIMIT="${SMOKE_STOP_LIMIT:-20}"

# The checkout this script belongs to, for the fake yt-dlp and the files the web UI must serve.
CHECKOUT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FAKE_YTDLP="$CHECKOUT/tests/fakes/yt_dlp_fake.py"

# Unique per run, so a container left by an aborted run cannot collide with these.
WEB="ytm-smoke-web-$$"
WORKER="ytm-smoke-worker-$$"
STALLED="ytm-smoke-stalled-$$"

# data/, staging/ and library/ for /app/data, /downloads and /media, owned by the user running the
# test. Both containers run as that user through PUID/PGID, so the trap can remove all they write.
WORKDIR="$(mktemp -d)"
mkdir "$WORKDIR/data" "$WORKDIR/staging" "$WORKDIR/library"
MOUNTS=(
    -v "$WORKDIR/data:/app/data"
    -v "$WORKDIR/staging:/downloads"
    -v "$WORKDIR/library:/media"
)
RUN_UID="$(id -u)"
RUN_GID="$(id -g)"
USER_ENV=(-e "PUID=$RUN_UID" -e "PGID=$RUN_GID")

# EXIT trap: prints each container's log, removes the containers and the temp tree, and exits
# with the script's own status.
cleanup() {
    local status=$?
    local name
    for name in "$WEB" "$WORKER" "$STALLED"; do
        if docker container inspect "$name" >/dev/null 2>&1; then
            echo "----- log of $name -----"
            docker logs "$name" 2>&1 || true
            docker rm -f "$name" >/dev/null 2>&1 || true
        fi
    done
    rm -rf "$WORKDIR" || true
    exit "$status"
}
trap cleanup EXIT

# docker run, with --platform when PLATFORM is set; the arguments are docker run's own.
docker_run() {
    if [[ -n "$PLATFORM" ]]; then
        docker run --platform "$PLATFORM" "$@"
    else
        docker run "$@"
    fi
}

# Runs the remaining arguments as a command every 2 s until it succeeds. Returns 1 when CONTAINER
# stops running first or TIMEOUT seconds pass; WHAT names the awaited state in the message.
wait_until() {
    local container="$1" what="$2"
    shift 2
    local deadline=$((SECONDS + TIMEOUT))
    until "$@"; do
        if [[ "$(docker container inspect -f '{{.State.Running}}' "$container")" != true ]]; then
            echo "$container stopped before $what" >&2
            return 1
        fi
        if ((SECONDS >= deadline)); then
            echo "$container: no $what within ${TIMEOUT}s" >&2
            return 1
        fi
        sleep 2
    done
}

# True once the web UI answers /health from inside its own container.
web_healthy() {
    docker exec "$WEB" curl -fsS http://127.0.0.1:8080/health >/dev/null 2>&1
}

# True once the worker has logged its component versions and reached its main loop.
worker_ready() {
    local logs
    logs="$(docker logs "$WORKER" 2>&1)" || return 1
    [[ "$logs" == *'Components: youtube-manager'* && "$logs" == *'entering main loop'* ]]
}

echo "==> Imports"
docker_run --rm --entrypoint python "$IMAGE" \
    -c "import youtube_manager.app, youtube_manager.worker"

echo "==> Tools"
docker_run --rm --entrypoint yt-dlp "$IMAGE" --version
docker_run --rm --entrypoint deno "$IMAGE" --version
docker_run --rm --entrypoint ffmpeg "$IMAGE" -version

# The web container runs first: it creates the database schema, which the worker waits for.
echo "==> Web UI (default command)"
docker_run -d --name "$WEB" "${USER_ENV[@]}" "${MOUNTS[@]}" "$IMAGE" >/dev/null
wait_until "$WEB" "/health" web_healthy
echo "/health answers"

# Fetches PATH from the web UI, inside its own container.
web_get() {
    docker exec "$WEB" curl -fsS "http://127.0.0.1:8080$1"
}

# The image must hold every static file and serve it unchanged; without one the pages lose their
# look or their script while /health still answers.
echo "==> Static files"
for file in "$CHECKOUT"/youtube_manager/static/*; do
    name="${file##*/}"
    if ! web_get "/static/$name" | cmp - "$file"; then
        echo "/static/$name is missing from the image or differs" >&2
        exit 1
    fi
    echo "/static/$name is served"
done
web_get /favicon.ico | cmp - "$CHECKOUT/youtube_manager/static/favicon.ico"
page="$(web_get /)"
for name in style.css app.js logo.svg icon-180.png site.webmanifest; do
    if [[ "$page" != *"/static/$name?v="* ]]; then
        echo "the start page does not load /static/$name" >&2
        exit 1
    fi
done

echo "==> Worker"
# /tmp is a tmpfs, as compose.example.yaml mounts it, so entrypoint.sh creates the cache directory
# on an empty mount and the heartbeat and path files go there as in a deployment.
docker_run -d --name "$WORKER" --tmpfs /tmp "${USER_ENV[@]}" "${MOUNTS[@]}" \
    "$IMAGE" worker >/dev/null
wait_until "$WORKER" "main loop" worker_ready
echo "worker reached its main loop"

# A component the worker cannot find reads 'not installed', 'unknown' or 'not found' in this line.
components="$(docker logs "$WORKER" 2>&1 | grep 'Components: youtube-manager')"
echo "$components"
missing='not installed|unknown|not found'
if [[ "$components" =~ $missing ]]; then
    echo "the worker is missing a component" >&2
    exit 1
fi

# tini as PID 1 forwards docker stop's SIGTERM to the worker and reaps orphaned yt-dlp and ffmpeg
# processes.
pid1="$(docker exec "$WORKER" cat /proc/1/cmdline | tr '\0' ' ')"
echo "worker PID 1: $pid1"
if [[ "$pid1" != *tini* ]]; then
    echo "PID 1 of the worker container is not tini" >&2
    exit 1
fi

# The web container keeps running: the stops below queue a job through it.
echo "==> Stop"
docker stop -t 30 "$WORKER" >/dev/null
if [[ "$(docker logs "$WORKER" 2>&1)" != *'YouTube worker stopped'* ]]; then
    echo "the worker did not log 'YouTube worker stopped' after SIGTERM" >&2
    exit 1
fi
echo "worker exit code: $(docker container inspect -f '{{.State.ExitCode}}' "$WORKER")"

# The stand-in for yt-dlp, executable by the containers' user: the checkout's copy lacks the
# executable bit. It is mounted read-only over the image's yt-dlp.
STAND_IN="$WORKDIR/yt-dlp"
cp "$FAKE_YTDLP" "$STAND_IN"
chmod 755 "$STAND_IN"

# Every row of the downloads table as "status retries", one per line, read by the web container.
job_rows() {
    docker exec -u "$RUN_UID:$RUN_GID" "$WEB" python -c '
import sqlite3
db = sqlite3.connect("file:/app/data/youtube.db?mode=ro", uri=True)
for status, retries in db.execute("SELECT status, auto_retry_attempts FROM downloads"):
    print(status, retries)
'
}

# Starts a worker whose yt-dlp hangs as the fake's MODE says, stops it once the hang has begun,
# and fails unless it exits 0 within STOP_LIMIT seconds, with the stand-in and its child each ended
# by the worker's SIGTERM and the job back in the queue with no retry used. Each stop has a marker
# folder of its own, so the second never sees the first one's files.
stop_during() {
    local mode="$1" what="$2"
    local markers="$WORKDIR/markers-$mode"
    mkdir "$markers"

    echo "==> Stop during a hanging $what"
    docker_run -d --name "$STALLED" --tmpfs /tmp "${USER_ENV[@]}" "${MOUNTS[@]}" \
        -v "$STAND_IN:/usr/local/bin/yt-dlp:ro" -v "$markers:/markers" \
        -e "YTDLP_FAKE_MODE=$mode" -e YTDLP_FAKE_MARKER_DIR=/markers \
        "$IMAGE" worker >/dev/null
    wait_until "$STALLED" "hanging $what" test -e "$markers/started"

    local started=$SECONDS
    docker stop -t 60 "$STALLED" >/dev/null
    local took=$((SECONDS - started))
    local code
    code="$(docker container inspect -f '{{.State.ExitCode}}' "$STALLED")"
    echo "the worker stopped in ${took}s with exit code $code"

    # 137 means docker stop had to kill it when the grace period ran out.
    if [[ "$code" != 0 ]]; then
        echo "the worker exited with $code, not 0" >&2
        return 1
    fi
    if ((took > STOP_LIMIT)); then
        echo "the worker took ${took}s to stop, more than ${STOP_LIMIT}s" >&2
        return 1
    fi
    if [[ "$(docker logs "$STALLED" 2>&1)" != *'YouTube worker stopped'* ]]; then
        echo "the worker did not log 'YouTube worker stopped'" >&2
        return 1
    fi
    # A missing marker means that process got no SIGTERM and only ended with the container.
    local marker
    for marker in child-stopped parent-stopped; do
        if [[ ! -e "$markers/$marker" ]]; then
            echo "no $marker marker: the worker did not end the stand-in's process group" >&2
            return 1
        fi
    done
    local rows
    rows="$(job_rows)"
    if [[ "$rows" != 'queued 0' ]]; then
        echo "the job should be back in the queue with no retry used, but reads: $rows" >&2
        return 1
    fi
    echo "the worker ended the stand-in and its child, and the job is back in the queue"
    docker rm "$STALLED" >/dev/null
}

# One video with a made-up id, queued through the web UI's own form; the stand-in answers for it.
echo "==> Queue a video"
docker exec "$WEB" curl -fsS -o /dev/null -H 'Origin: http://127.0.0.1:8080' \
    --data-urlencode 'url=https://www.youtube.com/watch?v=smoketest01' \
    --data-urlencode 'request_type=video' http://127.0.0.1:8080/add
rows="$(job_rows)"
if [[ "$rows" != 'queued 0' ]]; then
    echo "the video was not queued; the downloads table reads: $rows" >&2
    exit 1
fi

# The same job both times: the lookup stop puts it back in the queue, where the next worker finds
# it and this time reaches the download.
stop_during hang-tree-lookup lookup
stop_during hang-tree-download download

docker stop -t 30 "$WEB" >/dev/null
echo "web exit code: $(docker container inspect -f '{{.State.ExitCode}}' "$WEB")"

echo "Smoke test passed: $IMAGE ${PLATFORM:-(image platform)}"
