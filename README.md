# Whitespace

A self-hosted pastebin built with Flask. Supports syntax highlighting, file attachments, password-protected pastes, expiry options, and an admin panel. Live demo at [https://p.wenberg.net](https://p.wenberg.net).

## Features

- Syntax highlighting with auto-language detection
- Markdown pastes can be viewed as source or rendered, and copied either way. Raw HTML is shown as text and images as links
- [Optional password protection with AES-256-GCM encryption at rest](https://github.com/redeuxx/whitespace/blob/main/app/utils.py#L54)
- Expiry options: burn after read, 1h, 1d, 1w, or never. Expired pastes and their attachments are deleted automatically
- File attachments (number of attachments is configurable)
- Fork pastes to create an editable copy
- Search across paste titles and content (private, password-protected, burn-after-read and expired pastes are never searched)
- Admin panel - manage pastes, ban IPs, toggle maintenance mode
- Rate-limiting options

## Deployment

- [Docker](docs/deploy-docker.md)
- [Docker reference: image and runtime rules](docs/docker.md)
- [Standalone](docs/deploy-standalone.md)

## Quick start (Docker)

```sh
git clone https://github.com/redeuxx/whitespace.git
cd whitespace/

cp .env.example .env
# edit .env: set SECRET_KEY, ADMIN_USERNAME, ADMIN_PASSWORD

docker compose up -d
```

The app listens on [http://localhost:8118](http://localhost:8118) on the Docker host only (the port is published on `127.0.0.1`), admin at `/admin`. It is meant to be run behind a reverse proxy that provides SSL: one on the same host can forward to `127.0.0.1:8118`; if the proxy runs in a container, see [Reverse proxy in a container](docs/deploy-docker.md#reverse-proxy-in-a-container).

See [.env.example](.env.example) for all configuration options (file upload limits, rate limits, pagination, database URL).

## Updating (Docker)

```sh
cd whitespace/
git pull
docker compose up -d
```

`up` rebuilds from the pulled code and fixes volume ownership on its own. On a server, `scripts/deploy.sh` does the same with a backup and a health check, and brings the previous version back if anything fails (see [Updating](docs/deploy-docker.md#updating)). Run `docker compose build --pull --no-cache && docker compose up -d` now and then to pick up base image and Alpine security updates.

Keep local changes (ports, networks) in `docker-compose.override.yml`, which is gitignored, rather than editing `docker-compose.yml`, so `git pull` never conflicts.

## Running tests (local)

```sh
uv sync
uv run pytest -n 4
```

`-n 4` runs the suite on 4 pytest-xdist workers. It is a local setting only, not in the pytest config, so other runners stay serial. Plain `uv run pytest` still works.
