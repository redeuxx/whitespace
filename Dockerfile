# Both images are pinned by tag and digest so the base and uv layers do not
# drift between builds; apk upgrade below still pulls current OS fixes.
# Dependabot (docker ecosystem) proposes updates for both.
FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

# The Alpine release is normally left unversioned (-alpine, not -alpine3.24):
# Dependabot keeps a tag's suffix, so this way its Python patch bumps also
# follow the Python image's default Alpine instead of stalling on an old one.
# Temporarily pinned to -alpine3.24: plain -alpine is Alpine 3.25, whose
# busybox 1.38.0-r9 has unfixed HIGH CVEs (CVE-2026-38753, CVE-2026-38754,
# CVE-2026-38755). Go back to plain -alpine once Alpine 3.25 ships a fixed
# busybox, since Dependabot will not move off the 3.24 suffix by itself.
FROM python:3.14.11-alpine3.24@sha256:2d0309daffb6d14e73222257fdbe8f2d8ab0bd992921aebbecbec0ad23d4423b

LABEL org.opencontainers.image.title="whitespace" \
      org.opencontainers.image.description="Self-hosted pastebin built with Flask" \
      org.opencontainers.image.source="https://github.com/redeuxx/whitespace" \
      org.opencontainers.image.licenses="MIT"

# Pull OS security fixes released after the base image was built.
RUN apk upgrade --no-cache

WORKDIR /app

# Install dependencies first (separate layer so it's cached on rebuilds).
# uv.lock is the only source of truth; requirements.txt is no longer committed
# because Dependabot treated every pin in it as an explicitly declared
# dependency and edited it without touching the lock.
#
# uv is mounted from the uv stage only for this step, so it never ships, and
# /tmp is a throwaway tmpfs so uv's lock files do not end up in the image.
# It syncs the lock straight into the system Python. pip is removed: nothing
# uses it at runtime, and its vendored urllib3, msgpack and setuptools carry
# CVEs that scanners flag. uv sync leaves pip alone, so uninstall it here.
# Bytecode is compiled at build time: the runtime user cannot write .pyc
# files, so without this every start recompiles everything in memory.
ENV UV_PROJECT_ENVIRONMENT=/usr/local UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
COPY pyproject.toml uv.lock ./
RUN --mount=from=uv,source=/uv,target=/bin/uv --mount=type=tmpfs,target=/tmp \
    uv sync --frozen --no-dev --no-install-project --no-cache \
 && python -m pip uninstall -y -q pip

# Copy application code. Listed explicitly so pyproject.toml and uv.lock (already
# copied above) are not stored twice; .dockerignore keeps the context to these.
COPY app app
COPY migrations migrations
COPY run.py gunicorn.conf.py entrypoint.sh LICENSE ./

# Code stays owned by root and read-only to the app. The unprivileged user
# owns only the data directories. New named volumes inherit this ownership;
# volumes created by older root images need a one-time chown (see
# docs/deploy-docker.md).
RUN python -m compileall -q app migrations run.py gunicorn.conf.py \
 && chmod +x entrypoint.sh \
 && adduser -D -u 1000 app \
 && mkdir -p uploads instance \
 && chown app:app uploads instance

# flask db upgrade needs this to locate the app
ENV FLASK_APP=run.py

USER app

EXPOSE 8118

# /healthz checks the database and ignores maintenance mode and IP bans.
# busybox wget ships with Alpine, so no extra package is needed.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8118/healthz || exit 1

CMD ["./entrypoint.sh"]
