"""gunicorn.conf.py: the access logger drops health probes and keeps the rest."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip('fcntl')  # gunicorn only imports on POSIX


def _load_conf():
    path = Path(__file__).parent.parent / 'gunicorn.conf.py'
    spec = importlib.util.spec_from_file_location('gunicorn_conf', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_access_logger_skips_healthz(monkeypatch):
    conf = _load_conf()
    from gunicorn.glogging import Logger

    logged = []
    monkeypatch.setattr(Logger, 'access', lambda self, resp, req, environ, t: logged.append(environ['PATH_INFO']))
    logger = conf.AccessLogger.__new__(conf.AccessLogger)

    logger.access(None, None, {'PATH_INFO': '/healthz'}, None)
    logger.access(None, None, {'PATH_INFO': '/'}, None)
    assert logged == ['/']
    assert conf.logger_class is conf.AccessLogger
