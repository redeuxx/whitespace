"""Container health endpoint used by the Dockerfile HEALTHCHECK."""


def test_healthz_ok(client):
    rv = client.get('/healthz')
    assert rv.status_code == 200
    assert rv.data == b'ok'


def test_healthz_ignores_maintenance_mode(app, client):
    from app.extensions import db
    from app.models import SiteSetting
    SiteSetting.query.filter_by(key='maintenance_mode').one().value = 'true'
    db.session.commit()

    assert client.get('/').status_code == 503
    assert client.get('/healthz').status_code == 200


def test_healthz_reports_database_failure(app, client, monkeypatch):
    from app.extensions import db

    def broken(*args, **kwargs):
        raise RuntimeError('database is gone')

    monkeypatch.setattr(db.session, 'execute', broken)
    assert client.get('/healthz').status_code == 503


def test_healthz_ignores_ip_bans(app, client):
    from app.extensions import db
    from app.models import BannedIP
    db.session.add(BannedIP(ip_address='127.0.0.1', reason='test'))
    db.session.commit()

    assert client.get('/').status_code == 403
    assert client.get('/healthz').status_code == 200
