"""Access control, sessions, headers, and rate limits.

Uses its own app fixture with no outer app context: Flask then gives every
request a fresh `g`, as in production, so login state never leaks between clients.
"""
import io
import socket

import pytest

from conftest import TestConfig


@pytest.fixture
def make_app():
    from app import _seed_settings, create_app
    from app.extensions import db, limiter

    created = []

    def make(**overrides):
        app = create_app(type('Config', (TestConfig,), overrides))
        with app.app_context():
            db.create_all()
            _seed_settings()
        created.append(app)
        return app

    yield make
    for app in created:
        with app.app_context():
            db.session.remove()
            db.drop_all()
            if app.config['RATELIMIT_ENABLED']:
                limiter.reset()
    limiter.enabled = False


@pytest.fixture
def app(make_app):
    return make_app()


def _new(client, **data):
    data.setdefault('content', 'some body text')
    return client.post('/new', data=data).headers['Location']


def _login(client, password='testpassword', **kwargs):
    return client.post('/admin/login', data={'username': 'admin', 'password': password}, **kwargs)


# BURN AFTER READ

@pytest.mark.parametrize('suffix', ['/raw', '/fork'])
def test_raw_and_fork_burn_the_paste(app, suffix):
    url = _new(app.test_client(), content='burn body', expiry='burn')
    reader = app.test_client()
    first = reader.get(url + suffix)
    assert first.status_code == 200 and b'burn body' in first.data
    assert first.headers['Cache-Control'] == 'no-store'
    assert reader.get(url + suffix).status_code == 404
    assert reader.get(url).status_code == 404


@pytest.mark.parametrize('suffix', ['', '/raw', '/fork'])
def test_head_does_not_burn(app, suffix):
    url = _new(app.test_client(), content='burn body', expiry='burn')
    reader = app.test_client()
    assert reader.head(url + suffix).status_code == 200
    assert b'burn body' in reader.get(url).data


def test_creator_preview_does_not_burn_or_link_to_raw(app):
    creator = app.test_client()
    url = _new(creator, content='burn body', expiry='burn')
    preview = creator.get(url).data
    assert b'burn body' in preview
    assert (url + '/raw').encode() not in preview
    assert b'burn body' in app.test_client().get(url).data


def test_locked_burn_paste_is_not_burned_without_the_password(app):
    url = _new(app.test_client(), content='burn body', expiry='burn', password='pw')
    reader = app.test_client()
    assert reader.get(url + '/raw').status_code == 403
    assert reader.get(url + '/fork').status_code == 403
    reader.post(url, data={'password': 'pw'})
    assert b'burn body' in reader.get(url).data
    assert reader.get(url).status_code == 404


# PARENT OF A FORK

@pytest.mark.parametrize('hidden', [{'visibility': 'private'}, {'expiry': 'burn'}])
def test_fork_does_not_reveal_an_unlisted_parent(app, hidden):
    client = app.test_client()
    parent = _new(client, title='HIDDEN TITLE', **hidden)
    slug = parent.rsplit('/', 1)[1]
    page = app.test_client().get(_new(client, parent_slug=slug)).data
    assert b'HIDDEN TITLE' not in page
    assert slug.encode() not in page


def test_fork_links_to_a_public_parent(app):
    client = app.test_client()
    parent = _new(client, title='Open parent')
    page = client.get(_new(client, parent_slug=parent.rsplit('/', 1)[1])).data
    assert b'Open parent' in page and f'href="{parent}"'.encode() in page


# SESSIONS

def test_password_is_not_stored_in_the_creators_session(app):
    client = app.test_client()
    _new(client, password='hunter2')
    with client.session_transaction() as sess:
        assert 'hunter2' not in str(dict(sess))


def test_session_cookie_stays_under_the_browser_limit(app):
    client = app.test_client()
    for i in range(40):
        url = _new(client, content='https://127.0.0.1/', title='t', expiry='burn')
    # Hashing dominates, so unlock a handful and fill the rest by hand.
    with client.session_transaction() as sess:
        sess['paste_passwords'] = [(f'slug{i:04}', 'p' * 40) for i in range(40)]
    url = _new(client, password='pw')
    rv = client.post(url, data={'password': 'pw'})
    assert len(rv.headers['Set-Cookie']) < 4096
    with client.session_transaction() as sess:
        assert len(sess['paste_passwords']) == 10
        assert len(sess['burn_previews']) == 20
    assert b'some body text' in client.get(url).data


def test_changing_the_admin_password_ends_sessions(app):
    client = app.test_client()
    _login(client)
    assert client.get('/admin/').status_code == 200
    app.config['ADMIN_PASSWORD'] = 'changed'
    assert client.get('/admin/').status_code == 302


def test_session_cookie_flags(app):
    from app.config import Config
    app.config['SESSION_COOKIE_SAMESITE'] = Config.SESSION_COOKIE_SAMESITE
    http = _login(app.test_client()).headers['Set-Cookie']
    https = _login(app.test_client(), headers={'X-Forwarded-Proto': 'https'}).headers['Set-Cookie']
    assert 'Secure' not in http
    assert 'Secure' in https and 'HttpOnly' in https and 'SameSite=Lax' in https


def test_non_ascii_login_is_rejected(app):
    assert _login(app.test_client(), password='pässwörd').status_code == 200


@pytest.mark.parametrize('key', ['', 'change-me-to-a-long-random-string'])
def test_placeholder_secret_key_is_reported(make_app, caplog, key):
    make_app(SECRET_KEY=key)
    assert 'SECRET_KEY' in caplog.text


# RATE LIMITS

def test_failed_logins_are_limited_and_successes_are_not_counted(make_app):
    app = make_app(RATELIMIT_ENABLED=True, RATE_LIMIT_LOGIN='3 per hour')
    for _ in range(5):
        assert _login(app.test_client()).status_code == 302
    codes = [_login(app.test_client(), password='wrong').status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_failed_paste_passwords_are_limited(make_app):
    app = make_app(RATELIMIT_ENABLED=True, RATE_LIMIT_LOGIN='3 per hour')
    url = _new(app.test_client(), password='pw')
    client = app.test_client()
    codes = [client.post(url, data={'password': 'wrong'}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert client.get('/admin/login').status_code == 200


def test_repeating_a_correct_paste_password_is_not_a_failure(make_app):
    app = make_app(RATELIMIT_ENABLED=True, RATE_LIMIT_LOGIN='2 per hour')
    url = _new(app.test_client(), password='pw')
    client = app.test_client()
    assert [client.post(url, data={'password': 'pw'}).status_code for _ in range(5)] == [302] + [200] * 4


# HEADERS

def test_security_headers(app):
    client = app.test_client()
    rv = client.get('/')
    assert rv.headers['X-Content-Type-Options'] == 'nosniff'
    assert rv.headers['X-Frame-Options'] == 'SAMEORIGIN'
    assert rv.headers['Referrer-Policy'] == 'same-origin'
    assert client.get('/admin/login').headers['Cache-Control'] == 'no-store'


# URL TITLE FETCH

@pytest.mark.parametrize('ip', [
    '127.0.0.1', '10.0.0.1', '169.254.169.254', '100.64.0.1', '224.0.0.1', '0.0.0.0',
    '::1', '::ffff:127.0.0.1', 'fd00::1',
])
def test_non_public_addresses_are_refused(monkeypatch, ip):
    from app import utils
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: [(0, 0, 0, '', (ip, 0))])
    with pytest.raises(ValueError):
        utils._resolve_safe_host('http://example.test/')


def test_https_fetch_connects_to_the_checked_ip_and_verifies_the_hostname(monkeypatch):
    from app import utils
    seen = {}

    class Context:
        def wrap_socket(self, sock, server_hostname=None, **kwargs):
            seen['server_hostname'] = server_hostname
            raise OSError('stop here')

    monkeypatch.setattr(utils, '_resolve_safe_host', lambda url: ('192.0.2.7', utils.urlparse(url)))
    monkeypatch.setattr(utils.ssl, 'create_default_context', lambda: Context())
    monkeypatch.setattr(utils.socket, 'create_connection',
                        lambda address, *a, **k: seen.update(address=address) or socket.socket())
    assert utils._fetch_url_title('https://example.test/page', 1) is None
    assert seen == {'address': ('192.0.2.7', 443), 'server_hostname': 'example.test'}


# LOGIN REDIRECT

@pytest.mark.parametrize('target, allowed', [
    ('/admin/pastes?filter=private', True),
    ('//evil.test', False), ('///evil.test', False), ('////evil.test', False),
    ('/\\evil.test', False), ('\\\\evil.test', False), ('/\t/evil.test', False),
    ('https://evil.test', False), ('javascript:alert(1)', False), ('evil', False), ('', False),
])
def test_login_only_redirects_to_local_paths(app, target, allowed):
    rv = _login(app.test_client(), query_string={'next': target})
    assert rv.headers['Location'] == (target if allowed else '/admin')


# AUTOMATIC BANS

def test_search_limit_does_not_ban(make_app):
    app = make_app(RATELIMIT_ENABLED=True, RATE_LIMIT_SEARCH='2 per hour')
    client = app.test_client()
    assert [client.get('/search?q=a').status_code for _ in range(3)] == [200, 200, 429]
    assert client.get('/').status_code == 200


def test_paste_limit_bans_but_forged_posts_do_not_count(make_app):
    app = make_app(RATELIMIT_ENABLED=True, RATE_LIMIT_PASTE='2 per hour', WTF_CSRF_ENABLED=True)
    client = app.test_client()
    assert [client.post('/new', data={'content': 'x'}).status_code for _ in range(4)] == [400] * 4
    app.config['WTF_CSRF_ENABLED'] = False
    assert [client.post('/new', data={'content': 'x'}).status_code for _ in range(3)] == [302, 302, 429]
    assert client.get('/').status_code == 403


# PASSWORDS AND LISTING

@pytest.mark.parametrize('password', [' padded ', '   '])
def test_password_whitespace_is_kept(app, password):
    url = _new(app.test_client(), password=password)
    reader = app.test_client()
    assert b'some body text' not in reader.get(url).data
    reader.post(url, data={'password': password})
    assert b'some body text' in reader.get(url).data


def test_search_is_empty_when_the_public_listing_is_off(app):
    from app.models import SiteSetting
    client = app.test_client()
    _new(client, title='LISTED')
    assert b'LISTED' in client.get('/search?q=body').data
    with app.app_context():
        SiteSetting.set('public_listing_enabled', 'false')
    assert b'LISTED' not in client.get('/search?q=body').data


def test_oldest_password_is_forgotten_first(app):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['paste_passwords'] = [(f'm{i}', 'p') for i in range(10)]
    url = _new(client, password='pw')
    client.post(url, data={'password': 'pw'})
    with client.session_transaction() as sess:
        slugs = [slug for slug, _ in sess['paste_passwords']]
    assert slugs == [f'm{i}' for i in range(1, 10)] + [url.rsplit('/', 1)[1]]


def test_passwords_in_an_older_session_format_still_work(app):
    client = app.test_client()
    url = _new(client, password='pw')
    with client.session_transaction() as sess:
        sess['paste_passwords'] = {url.rsplit('/', 1)[1]: 'pw'}
    assert b'some body text' in client.get(url).data


# BURN AND HIDDEN PASTES, EDGE CASES

def test_creator_head_request_keeps_the_preview(app):
    creator = app.test_client()
    url = _new(creator, content='burn body', expiry='burn')
    creator.head(url)
    creator.get(url)
    assert b'burn body' in app.test_client().get(url).data


def _with_file(client, **data):
    data.update(content='x', attachments=(io.BytesIO(b'x'), 'a.txt'))
    return client.post('/new', data=data, content_type='multipart/form-data').headers['Location']


def test_burn_pastes_skip_attachments_with_a_warning(app):
    from app.models import Attachment
    client = app.test_client()
    assert b'were skipped' in client.get(_with_file(client, expiry='burn')).data
    with app.app_context():
        assert Attachment.query.count() == 0


def test_burn_attachments_are_not_served_without_burning(app):
    from app.extensions import db
    from app.models import Attachment
    client = app.test_client()
    url = _with_file(client)
    with app.app_context():
        att = Attachment.query.one()
        att_id = att.id
        att.paste.burn_after_read = True
        db.session.commit()
    for route in ('download', 'view'):
        assert client.get(f'{url}/{route}/{att_id}').status_code == 404


@pytest.mark.parametrize('data, shown', [({}, True), ({'visibility': 'private'}, False)])
def test_fork_form_does_not_prefill_a_hidden_title(app, data, shown):
    client = app.test_client()
    url = _new(client, title='PARENT', **data)
    assert (b'value="Fork of PARENT"' in client.get(url + '/fork').data) is shown
