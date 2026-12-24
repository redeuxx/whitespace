"""Automatic deletion of expired pastes."""
import io
import os
from datetime import timedelta

import pytest


@pytest.fixture
def expired_file(app, client):
    """An expired paste with an attachment next to a live one. Returns the stored file's path."""
    from app.extensions import db
    from app.models import Attachment, Paste, utcnow

    client.post('/new', data={'content': 'old', 'title': 'old', 'expiry': '1h',
                              'attachments': (io.BytesIO(b'x'), 'a.txt')}, content_type='multipart/form-data')
    client.post('/new', data={'content': 'live', 'title': 'live', 'expiry': '1h'})
    client.post('/new', data={'content': 'kept', 'title': 'kept'})
    Paste.query.filter_by(title='old').one().expires_at = utcnow() - timedelta(minutes=1)
    db.session.commit()
    return os.path.join(app.config['UPLOAD_FOLDER'], Attachment.query.one().stored_filename)


@pytest.fixture
def clock(monkeypatch):
    """Moves the app's monotonic clock forward."""
    import app as package
    real, offset = package.time.monotonic, [0]
    monkeypatch.setattr(package.time, 'monotonic', lambda: real() + offset[0])
    return offset


def _titles():
    from app.models import Paste
    return sorted(p.title for p in Paste.query)


def test_health_probe_purges_after_the_interval(client, expired_file, clock):
    from app.models import Attachment
    client.get('/healthz')
    assert _titles() == ['kept', 'live', 'old']

    clock[0] = 301
    assert client.get('/healthz').status_code == 200
    assert _titles() == ['kept', 'live']
    assert Attachment.query.count() == 0
    assert not os.path.exists(expired_file)


def test_failed_purge_does_not_fail_the_request(client, expired_file, clock, monkeypatch, caplog):
    from app import utils

    def boom():
        raise RuntimeError('disk trouble')

    monkeypatch.setattr(utils, 'purge_expired_pastes', boom)
    clock[0] = 301
    assert client.get('/').status_code == 200
    assert 'could not delete expired pastes' in caplog.text


def test_admin_purge_button(admin_client, expired_file):
    rv = admin_client.post('/admin/pastes/purge-expired', follow_redirects=True)
    assert b'Purged 1 expired' in rv.data
    assert _titles() == ['kept', 'live']
    assert not os.path.exists(expired_file)


def _reuse_id_before(monkeypatch, slug, kind='is_delete'):
    """Before the next DELETE (or UPDATE), replace the paste by a live one that gets the same id."""
    from app.extensions import db
    from app.models import Paste

    real, done = db.session.execute, []

    def racing(stmt, *args, **kwargs):
        if getattr(stmt, kind, False) and not done:
            done.append(True)
            old_id = real(db.select(Paste.id).where(Paste.slug == slug)).scalar_one()
            real(db.delete(Paste).where(Paste.slug == slug))
            real(db.insert(Paste).values(id=old_id, slug='newcomer', title='new', content='new'))
            db.session.commit()
        return real(stmt, *args, **kwargs)

    monkeypatch.setattr(db.session, 'execute', racing)
    return done


@pytest.mark.parametrize('how', ['purge', 'view', 'burn', 'admin'])
def test_a_new_paste_reusing_the_id_survives(admin_client, monkeypatch, how):
    from app.extensions import db
    from app.models import Paste, utcnow
    from app.utils import purge_expired_pastes

    burn = how == 'burn'
    db.session.add(Paste(slug='victim', title='old', content='old', burn_after_read=burn,
                         expires_at=None if burn else utcnow() - timedelta(minutes=1)))
    db.session.commit()
    done = _reuse_id_before(monkeypatch, 'victim')
    if how == 'purge':
        assert purge_expired_pastes() == 0
    elif how == 'admin':
        assert admin_client.post('/admin/pastes/victim/delete').status_code == 404
    else:
        assert admin_client.get('/p/victim').status_code == 410
    assert done and _titles() == ['new']


def test_paste_deleted_while_rendering_gives_410(app, client, sample_paste, monkeypatch):
    from sqlalchemy.orm.exc import ObjectDeletedError

    from app.routes import main

    def gone(*args, **kwargs):
        raise ObjectDeletedError(sample_paste._sa_instance_state)

    monkeypatch.setattr(main, 'render_template', gone)
    assert client.get('/p/testslug1').status_code == 410


def test_view_never_shows_a_new_paste_reusing_the_id(client, sample_paste, monkeypatch):
    done = _reuse_id_before(monkeypatch, 'testslug1', kind='is_update')
    rv = client.get('/p/testslug1')
    assert done and rv.status_code == 410
    assert b'newcomer' not in rv.data


def test_view_commits_only_after_rendering(client, sample_paste, monkeypatch):
    # The write lock must still be held while the page renders.
    from app.extensions import db
    from app.routes import main

    events = []
    render, commit = main.render_template, db.session.commit
    monkeypatch.setattr(main, 'render_template', lambda *a, **k: events.append('render') or render(*a, **k))
    monkeypatch.setattr(db.session, 'commit', lambda: events.append('commit') or commit())
    assert client.get('/p/testslug1').status_code == 200
    assert events == ['render', 'commit']
