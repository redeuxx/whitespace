# Whitespace

A self-hosted pastebin built with Flask. Supports syntax highlighting, file attachments, password-protected pastes, expiry options, and an admin panel. Live demo at [https://p.wenberg.net](https://p.wenberg.net).

## Features

- Syntax highlighting with auto-language detection
- [Optional password protection with AES-256-GCM encryption at rest](https://github.com/redeuxx/whitespace/blob/main/app/utils.py#L47)
- Expiry options: burn after read, 1h, 1d, 1w, or never
- File attachments (number of attachments is configurable)
- Fork pastes to create an editable copy
- Full-text search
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

# set SECRET_KEY, ADMIN_USERNAME, ADMIN_PASSWORD
cp .env.example .env

docker compose up -d --build
```

App runs at [http://localhost:8118](http://localhost:8118), admin at `/admin`. This app is meant to be run behind a reverse proxy that provides SSL.

See [.env.example](.env.example) for all configuration options (file upload limits, rate limits, pagination, database URL).

## Updating (Docker)

```sh
cd whitespace/
git pull
docker compose up -d
```

`up` rebuilds from the pulled code and fixes volume ownership on its own. On a server, `scripts/deploy.sh` does the same with a backup and a health check, and brings the previous version back if anything fails (see [Updating](docs/deploy-docker.md#updating)). Run `docker compose build --pull --no-cache && docker compose up -d` now and then to pick up base image and Alpine security updates.

## Running tests (local)

```sh
uv sync
uv run pytest -n 4
```

`-n 4` runs the suite on 4 pytest-xdist workers. It is a local setting only, not in the pytest config, so other runners stay serial. Plain `uv run pytest` still works.
