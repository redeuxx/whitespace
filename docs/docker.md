# Docker reference

What the image and the compose file are expected to do, and how to check it.
Use this as the checklist when changing the `Dockerfile`, `.dockerignore`,
`docker-compose.yml` or `entrypoint.sh`. For installing and running the app,
see [deploy-docker.md](deploy-docker.md).

## Image

| Rule | How it is met here |
|------|--------------------|
| Pin every image by tag and digest | `python:<x.y.z>-alpine@sha256:...` (temporarily `-alpine3.24`, see below) and `ghcr.io/astral-sh/uv:<ver>@sha256:...`. Dependabot (`docker` ecosystem) proposes the bumps. The digest is the actual pin: `-alpine` floats across Alpine releases, so never drop the digest. Never use `latest` or a floating minor tag. |
| Small base | Alpine (`python:<x.y.z>-alpine`, temporarily `-alpine3.24`). Base layers are immutable, so deleting files from them in a later layer does not shrink the image. Choose a smaller base instead. |
| Pick up OS fixes | `apk upgrade --no-cache` right after `FROM`. |
| No build tools in the final image | uv is bind-mounted from the `uv` stage only for `uv sync`, so it never ships. pip is uninstalled after the sync. |
| Reproducible dependencies | `uv sync --frozen` from `uv.lock`. No `requirements.txt`. |
| Cache-friendly layer order | Base, OS upgrade, `pyproject.toml` + `uv.lock`, dependency install, then app code. Editing code does not reinstall dependencies. |
| Minimal build context | `.dockerignore` is an allowlist: everything is excluded and only `app/`, `migrations/`, `run.py`, `gunicorn.conf.py`, `entrypoint.sh`, `pyproject.toml`, `uv.lock` and `LICENSE` are re-included. A new file in the repo stays out of the image unless it is added there on purpose. `.env` is never in the context. |
| Copy only what runs | Explicit `COPY` lines, so nothing lands twice and tests, docs and tooling stay out. |
| No secrets in layers | Configuration comes from `.env`, mounted read-only at runtime. Nothing secret is passed as `ARG` or `ENV`. |
| Non-root | Runs as `app` (uid 1000). Code is owned by root and read-only to the app; `app` owns only `uploads/` and `instance/`. |
| Bytecode precompiled | `UV_COMPILE_BYTECODE=1` for dependencies and `compileall` for the app, because the runtime user cannot write `.pyc` files. |
| Health check | `HEALTHCHECK` calls `/healthz` with busybox `wget`. The endpoint runs `SELECT 1`, returns 503 if the database is unreachable, and ignores maintenance mode and IP bans. |
| Signals | `CMD` in exec form, and `entrypoint.sh` ends with `exec gunicorn`, so gunicorn is PID 1 and gets `SIGTERM` for a graceful stop. |
| Metadata | OCI labels for title, description, source and license. |
| Shell scripts | LF line endings forced by `.gitattributes`, so a Windows checkout still builds a working image. |

## Runtime (docker-compose.yml)

| Rule | Setting |
|------|---------|
| `git pull && docker compose up -d` runs the pulled code | `pull_policy: build` rebuilds on every `up` (cached layers make it quick) |
| Volumes writable by the app user, also after upgrades from root images | One-shot `fix-permissions` service that `web` waits for: chowns only wrongly owned files, never fails (warns instead), only `CHOWN` and `DAC_READ_SEARCH`, no network, read-only |
| Not reachable except through the reverse proxy | `127.0.0.1:8118:8118`; a containerized proxy joins through `docker-compose.proxy.yml` (copied to the gitignored `docker-compose.override.yml`) on a network shared only with the proxy |
| Read-only root filesystem | `read_only: true` |
| Writable scratch space only where needed | `tmp_data` volume at `/tmp`. Werkzeug spools uploads over 500 KB there. It is disk-backed rather than tmpfs because a request can carry `MAX_FILE_SIZE_MB x MAX_ATTACHMENTS` (over 1 GB with large limits) per thread, which would otherwise have to fit in RAM. Spool files are unlinked on creation, so the volume stays empty. |
| No Linux capabilities | `cap_drop: [ALL]` |
| No privilege escalation | `security_opt: [no-new-privileges:true]` |
| Resource limits | `mem_limit: 1g`, `cpus: 1.0`, `pids_limit: 128` |
| Logging | Gunicorn access and error logs to stdout/stderr (`gunicorn.conf.py`), health probes skipped |
| Bounded logs | `json-file`, `max-size: 10m`, `max-file: 3` on both services |
| Persistent data in named volumes | `uploads_data`, `db_data` (`tmp_data` holds only in-flight upload spools) |
| Restart on failure or reboot | `restart: unless-stopped` |

Gunicorn settings live in `gunicorn.conf.py`: the control socket is disabled
because it needs a writable `$HOME`, and the heartbeat file is on `/dev/shm`.

## Deploying

Homelab updates are `git pull && docker compose up -d`. For a server, use
`scripts/deploy.sh` (see [deploy-docker.md](deploy-docker.md#updating)): build
while the old container serves, stop, back up, start, wait for healthy;
restart the previous container if anything fails while the app is down, and
roll back to the previous image and the backup if the new one never becomes
healthy.

After changing `scripts/deploy.sh`, run `scripts/test-deploy.sh` on a dev
machine (needs `.env` and a free port 8118; it retags `whitespace:latest`). It
injects failures and checks the app is running afterwards, on the original
container where that applies: a failed build, a failed backup, closed stdout
and stderr, a closed pipe, SIGTERM and SIGHUP to the process group, a second
signal during recovery, a signal while the stop is still in progress, a new
version that never becomes healthy (rollback and volume restore), and a first
deploy over a stack started by the previous compose file.

## Checking a change

Build and start:

```sh
docker compose build --pull --no-cache
docker compose up -d
docker compose ps          # STATUS should read "(healthy)" within about 30 s
docker compose logs web    # access lines, no errors from gunicorn or the app
```

Check the hardening is applied:

```sh
docker inspect "$(docker compose ps -q web)" --format \
  'ro={{.HostConfig.ReadonlyRootfs}} caps={{.HostConfig.CapDrop}} sec={{.HostConfig.SecurityOpt}} mem={{.HostConfig.Memory}} pids={{.HostConfig.PidsLimit}}'
docker compose exec web sh -c 'id; grep -E "CapEff|NoNewPrivs" /proc/1/status'
```

Expected: `ro=true`, `caps=[ALL]`, uid 1000, `CapEff: 0000000000000000`,
`NoNewPrivs: 1`. Then create a paste with an attachment over 500 KB, which
exercises the `/tmp` volume.

Check what ended up in the image:

```sh
docker image ls whitespace
docker history whitespace:latest
docker run --rm --entrypoint ls whitespace:latest /app
```

`/app` should hold only `app`, `migrations`, `run.py`, `gunicorn.conf.py`, `entrypoint.sh`,
`pyproject.toml`, `uv.lock`, `LICENSE`, `__pycache__` (bytecode for
`run.py` and `gunicorn.conf.py`) and the empty `uploads` and `instance`
directories.

## Vulnerability scans

Scan with both Trivy and Grype, locally, against a freshly built image. They
use different databases and each catches findings the other misses. Config is
in `trivy.yaml` and `.grype.yaml`. Trivy exceptions go in `.trivyignore`,
Grype's in the `ignore:` list of `.grype.yaml`, kept in sync, each with a
reason and an expiry date.

```sh
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
  -v trivy-cache:/root/.cache -v "$PWD:/src" -w /src \
  aquasec/trivy:0.76.2 image --config trivy.yaml whitespace:latest

docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
  -v grype-db:/cache -e GRYPE_DB_CACHE_DIR=/cache -v "$PWD:/src" -w /src \
  anchore/grype:v0.121.3 whitespace:latest --fail-on high
```

Also run `trivy fs .`, `trivy config .` and `trivy fs --scanners secret .` on
the source tree. Before a release, refresh both databases first (`trivy clean
--vuln-db`, `grype db update`).

## Updating pinned images

Dependabot opens the pull requests for new patch releases. It only proposes
tags with the same suffix as the current one, which is why the base tag is
normally `-alpine` and not `-alpine3.24`: a pinned Alpine release would stop
getting updates once the Python images drop it. With `-alpine`, any python PR,
including a digest-only one that keeps the tag, can move to a newer default
Alpine release, so build and scan every python digest change locally before
merging (there is no CI). Python minor versions (3.15) are
ignored in `.github/dependabot.yml` and bumped by hand.

The tag is temporarily `-alpine3.24`: plain `-alpine` is Alpine 3.25,
whose busybox has unfixed HIGH CVEs (see the comment above `FROM` in the
Dockerfile). Until that is fixed, Dependabot stays on 3.24 and manual bumps
use `-alpine3.24` too. Switch back to plain `-alpine` once 3.25 has a
fixed busybox and a scan of it is clean, and revert the bump command below
with it.

To bump by hand, look up the new digest and replace both the tag and the
digest in the `FROM` line:

```sh
docker buildx imagetools inspect python:<x.y.z>-alpine3.24 | head -3
docker buildx imagetools inspect ghcr.io/astral-sh/uv:<version> | head -3
```

Use the index digest (the multi-arch one shown on the `Digest:` line), not a
per-platform digest, so the image still builds on both amd64 and arm64.
