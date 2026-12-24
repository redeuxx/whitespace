# Deploying as a Standalone App

## Prerequisites

- Python 3.14+
- [uv](https://github.com/astral-sh/uv)

## Steps

### 1. Clone and enter the project

```sh
git clone https://github.com/redeuxx/whitespace.git
cd whitespace
```

### 2. Install dependencies

Dependencies are pinned in `uv.lock`, which is the only source of truth, so
[uv](https://github.com/astral-sh/uv) is needed to install them:

```sh
uv sync --no-dev
```

That creates `.venv` with the exact locked versions. To use pip instead,
generate a requirements file from the lock first (it is gitignored on
purpose, committing it is what caused dependency updates to drift):

```sh
uv export --no-dev --no-hashes -o requirements.txt
python -m venv .venv
source .venv/bin/activate      # Linux/macOS
.venv\Scripts\activate         # Windows
pip install -r requirements.txt
```

### 3. Configure environment

```sh
cp .env.example .env
```

Edit `.env` at minimum:

```env
SECRET_KEY=<long-random-string>
ADMIN_USERNAME=<your-admin-username>
ADMIN_PASSWORD=<your-admin-password>
```

Generate a secure secret key:

```sh
python -c "import secrets; print(secrets.token_hex(32))"
```

### 4. Create required directories

```sh
mkdir -p uploads instance
```

### 5. Run database migrations

```sh
export FLASK_APP=run.py    # Linux/macOS
set FLASK_APP=run.py       # Windows

flask db upgrade
```

### 6. Start the app

**Development** (Flask dev server, port 5000):

```sh
python run.py
```

**Production** (gunicorn, port 8118 - mirrors the Docker setup):

```sh
gunicorn run:app
```

Run it from the repo directory: gunicorn loads `gunicorn.conf.py` from there
(port 8118, one worker, four threads, access log to stdout). Command-line flags
override it; use `--bind` for a different host or port. Behind a reverse proxy
on the same host, bind to loopback (`gunicorn --bind 127.0.0.1:8118 run:app`):
the app trusts the proxy's `X-Forwarded-For`, so clients must not reach it
directly. Keep one worker, since rate limits are counted in memory per worker.

## Keeping it running (Linux)

Create a systemd service at `/etc/systemd/system/whitespace.service`:

```ini
[Unit]
Description=Whitespace pastebin
After=network.target

[Service]
WorkingDirectory=/path/to/whitespace
EnvironmentFile=/path/to/whitespace/.env
ExecStart=/path/to/whitespace/.venv/bin/gunicorn run:app
Restart=on-failure
User=www-data

[Install]
WantedBy=multi-user.target
```

Then enable and start it:

```sh
sudo systemctl daemon-reload
sudo systemctl enable whitespace
sudo systemctl start whitespace
```

## Reverse proxy (recommended for production)

Put nginx or Caddy in front of gunicorn to handle TLS and static files.

**Nginx example** (`/etc/nginx/sites-available/whitespace`):

```nginx
server {
    listen 80;
    server_name example.com;

    client_max_body_size 101M;  # MAX_FILE_SIZE_MB x MAX_ATTACHMENTS + 1

    location / {
        proxy_pass http://127.0.0.1:8118;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
    }
}
```

**Caddy example** (`Caddyfile`):

```
example.com {
    reverse_proxy 127.0.0.1:8118
}
```

## Configuration reference

All options are set via `.env`:

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_KEY` | - | **Required.** Signs sessions and is part of the key for password-protected pastes, so changing it makes existing ones unreadable |
| `DATABASE_URL` | `sqlite:///whitespace.db` | SQLAlchemy connection string |
| `ADMIN_USERNAME` | `admin` | Admin panel username |
| `ADMIN_PASSWORD` | `changeme` | Admin panel password |
| `UPLOAD_FOLDER` | `uploads` | Path for file attachments. Use a separate folder for each database, and restore both from the same backup: files over a day old that the database does not refer to are deleted |
| `MAX_FILE_SIZE_MB` | `10` | Max upload size per file |
| `MAX_ATTACHMENTS` | `10` | Max attachments per paste |
| `RATE_LIMIT_PASTE` | `20 per hour` | Paste creation rate limit. Going over it bans the IP for a day |
| `RATE_LIMIT_SEARCH` | `60 per hour` | Search rate limit |
| `RATE_LIMIT_LOGIN` | `20 per hour` | Limit on wrong admin logins and wrong paste passwords, per IP |
| `PASTES_PER_PAGE` | `20` | Pagination page size |
