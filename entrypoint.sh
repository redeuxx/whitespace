#!/bin/sh
set -e

for dir in /app/instance /app/uploads; do
    if [ ! -w "$dir" ]; then
        echo "error: $dir is not writable by $(id -un) (uid $(id -u))." >&2
        echo "Volumes created by images before v1.0.5 are owned by root and need a one-time chown." >&2
        echo "See 'Upgrading from a root image' in docs/deploy-docker.md." >&2
        exit 1
    fi
done

flask db upgrade

# One worker so Flask-Limiter's in-memory counts are shared by all
# requests; move limits to Redis before adding workers.
# Heartbeat file on tmpfs: /tmp is disk-backed here and can block the worker.
# The control socket (gunicornc) is unused and would need a writable $HOME,
# which the read-only root filesystem does not have.
exec gunicorn --bind 0.0.0.0:8118 --workers 1 --threads 4 --worker-tmp-dir /dev/shm \
    --no-control-socket run:app
