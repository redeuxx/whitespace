#!/bin/sh
set -e

for dir in /app/instance /app/uploads; do
    if [ ! -w "$dir" ]; then
        echo "error: $dir is not writable by $(id -un) (uid $(id -u))." >&2
        echo "Volumes created by images before v1.0.5 are owned by root. docker-compose.yml fixes" >&2
        echo "this on start (fix-permissions service); without it, see 'Upgrading from a root image'" >&2
        echo "in docs/deploy-docker.md." >&2
        exit 1
    fi
done

flask db upgrade

# Settings (workers, logging and so on) are in gunicorn.conf.py, which gunicorn
# loads from the working directory.
exec gunicorn run:app
