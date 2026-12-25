#!/bin/sh
# Deploy the current checkout with a backup and automatic recovery. Run it on
# the Docker host after `git pull`. Plain `git pull && docker compose up -d`
# also works; this script adds the safety below.
#
#   1. Build the new image while the old container keeps serving, and keep the
#      old image as <image>:previous.
#   2. Check there is room for a backup, stop the app, back up the data volumes
#      and .env, and verify the archive holds every file.
#   3. Start the new container, wait until it reports healthy, and remove the
#      exited fix-permissions container.
#
# If anything fails while the app is stopped (an error, Ctrl-C, a hangup, a
# closed pipe), the previous container is started again. If the script is
# interrupted after the new container started, it still finishes the health
# check. If the new container does not become healthy, the volumes are restored
# from the backup and the previous image is started again (writes made by the
# new version are discarded).
#
# BACKUP_ROOT     where backups, the deploy log and the lock file go (default:
#                 $HOME). Each run writes whitespace-backup-YYYYMMDD-HHMMSS/
#                 there and appends to whitespace-deploy.log (last 1000 lines
#                 kept). Old backups are not removed; prune them yourself.
# HEALTH_TIMEOUT  seconds to wait for a container to report healthy
#                 (default: 120).
set -eu
umask 077
# A closed stdout/stderr must make writes fail, not kill the script before it
# can bring the app back. Child processes inherit the ignore.
trap '' PIPE

cd "$(dirname "$0")/.."

backup_root=${BACKUP_ROOT:-$HOME}
health_timeout=${HEALTH_TIMEOUT:-120}
case $health_timeout in
    '' | *[!0-9]*) echo "error: HEALTH_TIMEOUT must be a whole number of seconds" >&2; exit 2 ;;
esac
log_file=$backup_root/whitespace-deploy.log
phase=build     # build, stopped, started, unhealthy, finished: what a failure has to undo
old=""          # the previous container
backup=""

# LOGGING
# Key steps go to the log file with a timestamp and to stderr. Neither may
# abort the script.
log() {
    { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$log_file"; } 2>/dev/null || true
    printf '%s\n' "$*" >&2 || true
}
if [ -f "$log_file" ]; then
    trimmed=$(mktemp "$log_file.XXXXXX")
    if ! { tail -n 1000 "$log_file" > "$trimmed" && mv "$trimmed" "$log_file"; }; then
        rm -f "$trimmed"
    fi
fi

# One deploy at a time.
if command -v flock > /dev/null 2>&1; then
    exec 9>> "$backup_root/whitespace-deploy.lock"
    if ! flock -n 9; then
        echo "error: another deploy is running" >&2
        exit 1
    fi
fi

# Recovery commands run in their own session, so a terminal Ctrl-C or hangup
# cannot kill them halfway.
if setsid -w true 2>/dev/null; then
    detach="setsid -w"
elif command -v setsid > /dev/null 2>&1; then
    detach=setsid
else
    detach=""
fi
detached() {
    # shellcheck disable=SC2086 # $detach is a command and its flag
    $detach "$@"
}

health_of() {
    detached docker inspect -f \
        '{{if .State.Health}}{{.State.Health.Status}}{{else if .State.Running}}healthy{{else}}stopped{{end}}' \
        "$1" 2>/dev/null || echo missing
}

# The one-shot fix-permissions container has done its work once the app is
# healthy. Keep its output (ownership warnings) in the log and remove it, so no
# exited container is left behind. The next `docker compose up` recreates it.
remove_helper() {
    detached docker compose logs --no-color fix-permissions >> "$log_file" 2>&1 < /dev/null || true
    detached docker compose rm -f fix-permissions >> "$log_file" 2>&1 < /dev/null ||
        log "warning: could not remove the exited fix-permissions container"
}

# Wait until the web container is healthy; fail on unhealthy or timeout.
wait_healthy() {
    waited=0
    container=$(detached docker compose ps -q web < /dev/null)
    while :; do
        health=$(health_of "$container")
        if [ "$health" = healthy ]; then
            remove_helper
            return 0
        fi
        if [ "$health" != starting ] || [ "$waited" -ge "$health_timeout" ]; then
            detached docker compose logs --tail 50 web >> "$log_file" 2>&1 < /dev/null || true
            log "container is $health after ${waited}s (last 50 log lines in $log_file)"
            return 1
        fi
        sleep 2
        waited=$((waited + 2))
    done
}

# RECOVERY
restart_previous() {
    # A stop cut short on the client side still completes in the daemon, so
    # wait for it first (docker stop on a stopped container returns at once),
    # then start, and check the container really runs.
    for _ in 1 2 3; do
        detached docker stop -t 30 "$old" >> "$1" 2>&1 < /dev/null
        detached docker start "$old" >> "$1" 2>&1 < /dev/null
        sleep 2
        if [ "$(detached docker inspect -f '{{.State.Running}}' "$old" 2>/dev/null < /dev/null)" = true ]; then
            log "previous container restarted"
            return 0
        fi
    done
    log "error: could not restart the previous container, run 'docker start $old'"
    return 1
}

rollback() {
    if [ -z "$previous_image" ]; then
        log "no previous image to roll back to; the new container is left as it is"
        return 1
    fi
    log "rolling back from $commit: restoring volumes from $backup and starting $previous_image"
    log "anything written while the new version ran is discarded"
    detached docker compose stop -t 30 web >> "$1" 2>&1 < /dev/null
    # The new version may have migrated the database, so restore the volumes
    # as they were when the app was stopped. Root with CHOWN, DAC_OVERRIDE and
    # FOWNER to empty the volumes and restore owners and modes.
    restore_script='find /app/instance /app/uploads -mindepth 1 -delete && tar xzf - -C /app'
    if ! detached docker compose run --rm -T --no-deps --pull never --user root \
            --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER --entrypoint sh web \
            -c "$restore_script" < "$backup/volumes.tgz" >> "$1" 2>&1; then
        log "error: could not restore the volumes. The app is stopped and the data is in $backup. To recover by hand:"
        log "  docker compose run --rm -T --no-deps --pull never --user root --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER --entrypoint sh web -c '$restore_script' < '$backup/volumes.tgz'"
        log "  docker tag $previous_image $image && docker compose up -d --no-build"
        return 1
    fi
    detached docker tag "$previous_image" "$image" >> "$1" 2>&1 < /dev/null
    detached docker compose up -d --no-build --force-recreate web >> "$1" 2>&1 < /dev/null
    if wait_healthy; then
        log "rolled back to the previous version. The checkout is still at $commit:"
        log "fix it or 'git checkout' the previous commit before running 'docker compose up' again,"
        log "since pull_policy: build would rebuild and start $commit"
        return 0
    fi
    log "error: the previous version did not become healthy either"
    return 1
}

finish() {
    status=$?
    trap - EXIT
    trap '' INT TERM HUP
    set +e
    out=$log_file
    { : >> "$out"; } 2>/dev/null || out=/dev/null
    case $phase in
        build) [ "$status" = 0 ] || log "deploy failed (exit $status) before the app was stopped; nothing changed" ;;
        stopped) log "deploy failed (exit $status) while the app was stopped"; restart_previous "$out" ;;
        started)
            # Interrupted (or another error) before the health result: finish
            # the health wait instead of throwing away a working deploy.
            log "deploy interrupted (exit $status) after the new container started; checking its health"
            if wait_healthy; then
                log "new version is healthy; keeping it"
            else
                rollback "$out"
            fi
            ;;
        unhealthy) log "new container did not become healthy"; rollback "$out" ;;
    esac
    if [ "$phase" != finished ] && [ "$status" = 0 ]; then
        status=1
    fi
    exit "$status"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# BUILD
commit=$(git rev-parse --short HEAD 2>/dev/null || echo unknown)
log "deploy started at $commit"
docker compose config --quiet
images=$(docker compose config --images)
image=$(printf '%s\n' "$images" | head -n 1)
[ -n "$image" ] || { log "error: no image name in docker-compose.yml"; exit 1; }
previous_image=""
old=$(docker compose ps -q web)
if [ -n "$old" ]; then
    previous_image=${image%:*}:previous
    docker tag "$(docker inspect -f '{{.Image}}' "$old")" "$previous_image"
fi
docker compose build --pull --no-cache
log "image built"

# Room for the backup: the volumes' size plus 1 GB to spare.
sizes=$(docker compose run --rm -T --no-deps --pull never --user root --cap-add DAC_READ_SEARCH \
    --entrypoint du web -sk /app/instance /app/uploads)
need_kb=$(printf '%s\n' "$sizes" | awk '{ s += $1 } END { print s + 1048576 }')
free_kb=$(df -Pk "$backup_root" | awk 'NR == 2 { print $4 }')
if [ "$free_kb" -lt "$need_kb" ]; then
    log "error: $backup_root has ${free_kb} KB free, the backup needs about ${need_kb} KB"
    exit 1
fi

backup=$backup_root/whitespace-backup-$(date +%Y%m%d-%H%M%S)
mkdir "$backup"
# Written through a redirect so umask 077 applies (cp would keep .env's mode).
cat .env > "$backup/env"

# STOP AND BACK UP
# Stopped so the SQLite file is not copied mid-write. A one-off container of
# the new image streams the archive to stdout; the file is created here, so
# umask 077 keeps it private. It runs as root with DAC_READ_SEARCH so files the
# app user cannot read (volumes from old root images) are still included.
# --pull never stops pull_policy: build from rebuilding while the app is down.
if [ -n "$old" ]; then
    phase=stopped
    log "stopping app"
    docker compose stop -t 30 web
fi
backup_run() {
    docker compose run --rm -T --no-deps --pull never --user root --cap-add DAC_READ_SEARCH \
        --entrypoint sh web -c "cd /app && $1"
}
backup_run 'tar czf - instance uploads' > "$backup/volumes.tgz"
expected=$(backup_run 'find instance uploads | wc -l')
listing=$(tar -tzf "$backup/volumes.tgz")
archived=$(printf '%s\n' "$listing" | wc -l)
if [ "$archived" -ne "$expected" ]; then
    log "error: backup holds $archived entries, the volumes have $expected"
    exit 1
fi
log "backup written to $backup ($archived entries)"

# START AND WAIT FOR HEALTHY
phase=started
docker compose up -d --no-build web
log "new container started"
if ! wait_healthy; then
    phase=unhealthy
    exit 1
fi
phase=finished
log "deployed: healthy after ${waited}s"
