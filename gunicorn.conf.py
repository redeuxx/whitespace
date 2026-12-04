"""Gunicorn settings, loaded automatically from the working directory (/app)."""
import os

from gunicorn.glogging import Logger

bind = "0.0.0.0:8118"

# One worker so Flask-Limiter's in-memory counts are shared by all requests;
# move limits to Redis before adding workers.
workers = 1
threads = 4

# Heartbeat file on tmpfs: /tmp is disk-backed here and can block the worker.
# Platforms without /dev/shm (macOS, standalone) keep gunicorn's default.
worker_tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else None

# The control socket (gunicornc) is unused and would need a writable $HOME,
# which the read-only root filesystem does not have.
control_socket_disable = True

# Request and error logs go to stdout/stderr, where Docker collects them
# (rotation is set in docker-compose.yml). %(h)s is the client IP as the app
# sees it: ProxyFix (app/__init__.py) replaces REMOTE_ADDR with the last
# X-Forwarded-For entry, or it is the direct peer when that header is missing.
# The full quoted X-Forwarded-For chain follows (earlier entries are
# client-supplied).
accesslog = "-"
errorlog = "-"
access_log_format = '%(t)s %(h)s "%({x-forwarded-for}i)s" "%(r)s" %(s)s %(b)s %(M)sms "%(a)s"'


class AccessLogger(Logger):
    """Skips the Docker health probe, which would otherwise log every 30s."""

    def access(self, resp, req, environ, request_time):
        if environ.get("PATH_INFO") != "/healthz":
            super().access(resp, req, environ, request_time)


logger_class = AccessLogger
