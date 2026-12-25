#!/bin/sh
# Tests scripts/deploy.sh by injecting a failure at each step and checking the
# app is running afterwards. Uses its own compose project and temp directories,
# needs .env in the repo root and port 8118 free, and retags whitespace:latest,
# so run it on a dev machine, not next to a running instance.
set -u
cd "$(dirname "$0")/.." || exit 1

export COMPOSE_PROJECT_NAME=whitespace-deploy-test
BACKUP_ROOT=$(mktemp -d)
export BACKUP_ROOT
fake=$(mktemp -d)
real_docker=$(command -v docker)
images_before=$(docker images -q --no-trunc | sort -u)
had_previous=$(docker image inspect whitespace:previous > /dev/null 2>&1 && echo yes || echo no)
pass=0
fail=0

cleanup() {
    trap - EXIT INT TERM
    docker compose down -v --remove-orphans > /dev/null 2>&1
    [ "$had_previous" = yes ] || docker rmi whitespace:previous > /dev/null 2>&1
    for id in $(docker images -q --no-trunc -f dangling=true); do
        case $images_before in *"$id"*) ;; *) docker rmi "$id" > /dev/null 2>&1 ;; esac
    done
    rm -rf "$fake" "$BACKUP_ROOT"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

check() {
    if [ "$1" = "$2" ]; then
        pass=$((pass + 1)); echo "  ok: $3"
    else
        fail=$((fail + 1)); echo "  FAIL: $3 (got '$1', want '$2')"
    fi
}
web() { docker compose ps -q web; }
helpers() { docker compose ps -aq fix-permissions | wc -l; }
healthy() {
    for _ in $(seq 1 60); do
        if [ "$(docker inspect -f '{{.State.Health.Status}}' "$(web)" 2>/dev/null)" = healthy ]; then
            echo yes; return
        fi
        sleep 1
    done
    echo no
}
# Put a docker wrapper first on PATH that runs $2 for "docker compose $1".
fake_docker() {
    cat > "$fake/docker" <<EOF
#!/bin/sh
if [ "\$1" = compose ] && [ "\$2" = "$1" ]; then $2; fi
exec "$real_docker" "\$@"
EOF
    chmod +x "$fake/docker"
}
no_fake() { rm -f "$fake/docker"; }
deploy() { PATH="$fake:$PATH" sh scripts/deploy.sh; }
# Start deploy.sh as its own process group (like a terminal job), wait until
# $1 holds (a shell condition), then send the signals in $2... to the group.
deploy_and_signal_when() {
    PATH="$fake:$PATH" setsid sh scripts/deploy.sh > /dev/null 2>&1 &
    pid=$!
    for _ in $(seq 1 300); do
        if eval "$1"; then break; fi
        sleep 1
    done
    shift
    for sig in "$@"; do
        kill "-$sig" "-$pid" 2> /dev/null
        sleep 1
    done
    wait "$pid"
}
# Same, once the app is stopped.
deploy_and_signal() {
    # shellcheck disable=SC2016 # evaluated later, on purpose
    deploy_and_signal_when '[ -z "$(web)" ]' "$@"
}

docker compose up -d > /dev/null 2>&1 || { echo "could not start the test stack"; exit 1; }
check "$(healthy)" yes "test stack healthy"

echo "success over a running app"
before_image=$(docker inspect -f '{{.Image}}' "$(web)")
deploy > /dev/null 2>&1
check "$?" 0 "exit 0"
check "$(healthy)" yes "new app healthy"
check "$(helpers)" 0 "exited fix-permissions container removed"
docker compose restart > /dev/null 2>&1
check "$?" 0 "docker compose restart works without it"
docker compose stop > /dev/null 2>&1
docker compose start > /dev/null 2>&1
check "$?" 0 "docker compose stop and start work without it"
check "$(healthy)" yes "and healthy"
for backup in "$BACKUP_ROOT"/whitespace-backup-*/; do :; done
check "$(find "${backup}volumes.tgz" "${backup}env" -perm 600 | wc -l)" 2 "backup files are mode 600"
check "$(tar -tzf "${backup}volumes.tgz" | grep -c '^instance/$')" 1 "backup has instance/"
check "$(docker image inspect -f '{{.Id}}' whitespace:previous)" "$before_image" "old image kept as :previous"

echo "build fails"
before=$(web)
fake_docker build 'echo injected >&2; exit 1'
deploy > /dev/null 2>&1
check "$?" 1 "exit 1"
check "$(web)" "$before" "same container still running"

echo "backup fails while the app is stopped"
fake_docker run 'case "$*" in *tar*) echo injected >&2; exit 1 ;; esac'
deploy > /dev/null 2>&1
check "$?" 1 "exit 1"
check "$(web)" "$before" "previous container restarted"
check "$(healthy)" yes "and healthy"

echo "same failure with stdout and stderr closed"
deploy >&- 2>&-
check "$?" 1 "exit 1"
check "$(web)" "$before" "previous container restarted"

echo "same failure with output piped to a reader that goes away (SIGPIPE)"
fake_docker run 'case "$*" in *tar*) sleep 5; echo injected >&2; exit 1 ;; esac'
PATH="$fake:$PATH" sh scripts/deploy.sh 2>&1 | sed '/stopping app/q' > /dev/null
check "$(web)" "$before" "previous container restarted"

echo "SIGTERM to the process group while the app is stopped"
fake_docker run 'case "$*" in *tar*) sleep 60 ;; esac'
deploy_and_signal TERM
check "$?" 143 "exit 143"
check "$(web)" "$before" "previous container restarted"

echo "SIGHUP, then a second signal during recovery"
deploy_and_signal HUP TERM INT
check "$?" 129 "exit 129"
check "$(web)" "$before" "previous container restarted"

echo "signal while the stop is still in progress"
# A throttled upload keeps gunicorn in its graceful shutdown, so the container
# is still running when the signal arrives and the stop finishes afterwards.
head -c 600000 /dev/zero > "$fake/upload.bin"
fake_docker stop "setsid curl -s -o /dev/null --limit-rate 20k -F attachments=@$fake/upload.bin http://127.0.0.1:8118/new &
  sleep 2; setsid \"$real_docker\" stop -t 30 $before > /dev/null 2>&1 & sleep 1; touch $fake/stopping; sleep 60"
deploy_and_signal_when "[ -f $fake/stopping ]" TERM
check "$(docker inspect -f '{{.State.Running}}' "$before")" true "container was still stopping when signalled"
sleep 5
check "$(web)" "$before" "previous container running after the stop finished"
check "$(healthy)" yes "and healthy"

echo "interrupted during the health wait: keep the healthy new version"
no_fake
before_image=$(docker inspect -f '{{.Image}}' "$(web)")
log=$BACKUP_ROOT/whitespace-deploy.log
started=$(grep -c 'new container started' "$log")
deploy_and_signal_when "[ \$(grep -c 'new container started' '$log') -gt $started ]" TERM
check "$?" 143 "exit 143"
check "$(healthy)" yes "app healthy"
check "$(docker inspect -f '{{.Image}}' "$(web)")" "$(docker image inspect -f '{{.Id}}' whitespace:latest)" \
    "running the new image"
check "$(grep -c 'new version is healthy; keeping it' "$BACKUP_ROOT/whitespace-deploy.log")" 1 "kept, not rolled back"

echo "new version never becomes healthy: roll back"
no_fake
before_image=$(docker inspect -f '{{.Image}}' "$(web)")
docker compose exec -T web touch /app/instance/before-deploy
fake_docker build "\"$real_docker\" compose build --pull --no-cache >&2 &&
  printf 'FROM whitespace:latest\nCMD [\"sh\", \"-c\", \"touch /app/instance/broken-ran; exit 1\"]\n' |
  \"$real_docker\" build -q -t whitespace:latest - >&2; exit \$?"
HEALTH_TIMEOUT=30 deploy > /dev/null 2>&1
check "$?" 1 "exit 1"
check "$(healthy)" yes "app healthy after rollback"
check "$(helpers)" 0 "exited fix-permissions container removed after rollback"
check "$(docker inspect -f '{{.Image}}' "$(web)")" "$before_image" "running the previous image"
files=$(docker compose exec -T web ls /app/instance)
check "$(printf '%s\n' "$files" | grep -c '^before-deploy$')" 1 "file from before the deploy kept"
check "$(printf '%s\n' "$files" | grep -c '^broken-ran$')" 0 "changes by the broken version undone"
check "$(grep -c 'rolled back to the previous version' "$BACKUP_ROOT/whitespace-deploy.log")" 1 "rollback logged"

echo "first deploy over a stack started by the old compose file (no fix-permissions)"
no_fake
docker compose down > /dev/null 2>&1
old_compose=$fake/old-compose.yml
git show v1.0.6:docker-compose.yml > "$old_compose"
docker compose -f "$old_compose" --project-directory . up -d > /dev/null 2>&1
check "$(healthy)" yes "old stack healthy"
before=$(web)
fake_docker run 'case "$*" in *tar*) echo injected >&2; exit 1 ;; esac'
deploy > /dev/null 2>&1
check "$?" 1 "exit 1"
check "$(web)" "$before" "previous container restarted"

echo "passed=$pass failed=$fail"
[ "$fail" = 0 ]
