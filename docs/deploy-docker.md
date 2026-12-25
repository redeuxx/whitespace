# Deploying with Docker

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) installed
- [Docker Compose](https://docs.docker.com/compose/install/) installed (included with Docker Desktop)

## Steps

### 1. Clone the repo

```sh
git clone https://github.com/redeuxx/whitespace.git
cd whitespace/
```

The repo ships a `docker-compose.yml` with the port, volumes and `.env` mount
already wired up, so there is nothing to write by hand.

### 2. Configure environment

```sh
cp .env.example .env
```

Edit `.env` at minimum:

```env
SECRET_KEY=<long-random-string>
ADMIN_USERNAME=<your-admin-username>
ADMIN_PASSWORD=<your-admin-password>
```

Generate a secure secret key if needed:

```sh
python -c "import secrets; print(secrets.token_hex(32))"
```

### 3. Build and start

```sh
docker compose up -d
```

This will:
- Build the image from the checkout
- Make sure the data volumes are owned by the app user
- Run database migrations automatically
- Start gunicorn on port **8118** (one worker, four threads, settings in `gunicorn.conf.py`)
- Report container health from `/healthz` (`docker compose ps` shows `healthy`)
- Persist uploads and the SQLite database in named Docker volumes

### 4. Access the app

Open [http://localhost:8118](http://localhost:8118) in your browser.

The admin panel is at [http://localhost:8118/admin](http://localhost:8118/admin).

## Managing the container

| Task | Command |
|------|---------|
| View logs | `docker compose logs -f web` |
| Check health | `docker compose ps` (look for `healthy`) |
| Stop | `docker compose down` |
| Restart | `docker compose restart` |
| Update | `git pull && docker compose up -d` (rebuilds automatically) |
| Update with a backup and health check | `git pull && scripts/deploy.sh` |
| Pick up base image and Alpine security fixes | `docker compose build --pull --no-cache && docker compose up -d` |
| Roll back to a known commit | `git checkout <sha>` then `docker compose up -d` |

## Updating

`git pull && docker compose up -d` is all an update needs. The compose file
sets `pull_policy: build`, so `up` rebuilds the image from the pulled code
(unchanged layers come from the build cache), and the `fix-permissions`
service fixes volume ownership before the app starts. Migrations run on start.
`fix-permissions` then stays listed as exited, which is normal;
`docker compose rm -f fix-permissions` removes it.

`scripts/deploy.sh` does the same with more safety, and is what to use on a
server you care about:

1. Builds the new image while the old container keeps serving, and keeps the
   old image as `whitespace:previous`.
2. Checks `$BACKUP_ROOT` (default `$HOME`) has room, stops the app, and backs
   up the volumes and `.env` to `whitespace-backup-YYYYMMDD-HHMMSS/` there
   (mode 600). The archive is checked to hold every file in the volumes.
3. Starts the new container and waits until it reports healthy
   (`HEALTH_TIMEOUT`, default 120 seconds). The exited `fix-permissions`
   container is then removed.

If anything fails while the app is stopped (an error, Ctrl-C, a dropped SSH
session, a closed output pipe), the previous container is started again. If
the script is interrupted after the new container started, it still finishes
the health check and keeps the new version if it is healthy. If the new
container does not become healthy, the volumes are restored from the backup
(in case a migration ran) and the previous image is started again; anything
written while the new version ran is discarded. The checkout still points at
the failed commit after a rollback, so fix it or `git checkout` the previous
commit before the next `docker compose up`, which would rebuild it.
Only one deploy runs at a time. Each run is recorded in
`$BACKUP_ROOT/whitespace-deploy.log` (last 1000 lines kept). Old backups are
not removed; prune them yourself.

The build cache keeps the Alpine package layer until the base image changes.
Run the `--pull --no-cache` build from the table now and then to pick up OS
security fixes in between.

Restore the database and the uploads folder together, from the same backup. The app deletes
upload files that are over a day old and belong to no paste, so files newer than a restored
database would be removed. With the default SQLite
database, `scripts/deploy.sh` handles both together.

## Data persistence

Three named volumes are used. `uploads_data` and `db_data` keep your data across
container restarts and rebuilds:

| Volume | Contents |
|--------|----------|
| `uploads_data` | Uploaded file attachments |
| `db_data` | SQLite database (`instance/whitespace.db`) |
| `tmp_data` | Upload spool files while a request is in flight (stays empty, no backup needed) |

To back up the database:

```sh
docker compose cp web:/app/instance/whitespace.db ./whitespace.db.bak
```

### Upgrading from a root image

The container runs as user `app` (uid 1000). Volumes created by images before
v1.0.5 ran as root and are owned by root. The `fix-permissions` service in
`docker-compose.yml` hands them to the app user before every start, so no
manual step is needed. If you run the image without this compose file, run the
same thing once before starting the app:

```sh
docker run --rm --user root --cap-drop ALL --cap-add CHOWN --cap-add DAC_READ_SEARCH \
  -v <uploads volume>:/app/uploads -v <db volume>:/app/instance \
  --entrypoint chown whitespace:latest -R app:app /app/uploads /app/instance
```

## Logs

Gunicorn writes one access line per request (time, client IP, the full
`X-Forwarded-For` chain, request, status, size, duration, user agent) and its errors to the container
output. Health probes to `/healthz` are not logged. Docker keeps at most three
10 MB log files per container (`logging` in `docker-compose.yml`), so logs
cannot fill the disk.

```sh
docker compose logs -f web          # follow
docker compose logs --since 1h web  # last hour
```

## Container hardening

`docker-compose.yml` runs the container with a read-only root filesystem, no
Linux capabilities, `no-new-privileges`, memory, CPU and process limits, and
log rotation. The only writable paths are the data volumes and a third volume,
`tmp_data`, mounted at `/tmp`, where uploads over 500 KB are buffered while a
request is handled. It is disk-backed, so raising `MAX_FILE_SIZE_MB` needs free
disk space, not more memory.

See [docker.md](docker.md) for the full list of image and runtime rules and
how to verify them.

## Changing the port

The app listens on **8118** internally (set in `gunicorn.conf.py`). To use a different host port, put it in `docker-compose.override.yml` (gitignored, so `git pull` never conflicts) rather than editing `docker-compose.yml`. `!override` replaces the port list instead of adding to it:

```yaml
services:
  web:
    ports: !override
      - "127.0.0.1:9000:8118"   # host:container
```

If you also use the proxy network from `docker-compose.proxy.yml`, put both in the same override file.

Keep the `127.0.0.1:` prefix. The app takes the client IP from the last `X-Forwarded-For` entry, which only a reverse proxy should set. Your proxy must add or overwrite that header (nginx: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`). Without it, clients can fake their IP and get around bans and rate limits.

## Reverse proxy in a container

The port is published on `127.0.0.1` only, so a reverse proxy running on the
host (or in a container with host networking) works as is, but one running in
its own container network (Nginx Proxy Manager, Traefik, Caddy, SWAG) cannot
reach it. Put the app and the proxy on a network that only the two of them
share:

1. Create the network and attach the proxy to it:

   ```sh
   docker network create whitespace-proxy
   ```

   In the proxy's own compose file, add it as an external network so it
   survives the proxy being recreated (add it to the service's existing
   `networks:` list if it has one, keeping the entries already there):

   ```yaml
   services:
     <proxy service>:
       networks:
         - default
         - whitespace-proxy
   networks:
     whitespace-proxy:
       external: true
   ```

   (`docker network connect whitespace-proxy <proxy container>` works too, but
   is lost when that container is recreated.)
2. Copy the example override and start the app:

   ```sh
   cp docker-compose.proxy.yml docker-compose.override.yml
   docker compose up -d
   ```

3. In the proxy, forward the site to `http://whitespace:8118`. If Traefik
   finds the app through Docker labels instead, also set the label
   `traefik.docker.network=whitespace-proxy`, since the app is on two networks.

Compose reads `docker-compose.override.yml` automatically, including in
`scripts/deploy.sh`, and the file is gitignored, so updates leave it alone.

Keep that network to the proxy and the app. The app trusts the last
`X-Forwarded-For` entry (and `X-Forwarded-Proto` and `X-Forwarded-Host`), so
any container that can reach it directly can fake its client IP and get around
bans and rate limits. The container also answers to `web` on that network,
which would collide with other apps reached as `web`. To join the proxy's
existing network anyway, set `PROXY_NETWORK=<network name>` in `.env` (edit the
file rather than appending with `echo`, which glues onto a last line without a
newline) and accept that every container on it is trusted.

Your proxy must append the client address to `X-Forwarded-For` or overwrite
the header with it. Nginx Proxy Manager and SWAG append; Traefik and Caddy
overwrite by default. Both work. Have it set `X-Forwarded-Proto` and
`X-Forwarded-Host` too, so clients cannot pass their own values through.

## Using a production database

Set `DATABASE_URL` in `.env` to a PostgreSQL or MySQL connection string:

```env
DATABASE_URL=postgresql://user:password@host:5432/whitespace
```

The image ships only the SQLite driver. Add one for your database first (for example
`uv add psycopg2-binary`) and rebuild. This setup is not covered by the tests, and
`scripts/deploy.sh` does not back up or restore an external database.

Add the database service to `docker-compose.yml` or point to an external host.
