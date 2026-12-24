"""What is stored, found, and rendered for a paste."""
import io

import pytest


def _new(client, **data):
    data.setdefault('content', 'some body text')
    return client.post('/new', data=data, content_type='multipart/form-data').headers['Location']


def test_content_keeps_indentation_and_uses_lf(client):
    url = _new(client, content='    if x:\r\n        y\r\n')
    assert client.get(url + '/raw').data == b'    if x:\n        y'


def test_whitespace_only_content_is_empty(client):
    assert b'cannot be empty' in client.post('/new', data={'content': ' \r\n\t '}).data


def test_title_is_capped_and_defaults_to_the_first_long_line(app, client):
    from app.models import Paste
    _new(client, title='t' * 500)
    lines = [f'line number {i} is long enough to be a title' for i in range(20)]
    _new(client, content='\n'.join(lines))
    assert [p.title for p in Paste.query.order_by(Paste.id)] == ['t' * 200, lines[0]]


def test_unknown_language_is_detected_instead(app, client):
    from app.models import Paste
    _new(client, content='{"a": [1, 2, 3]}', language='x injected-class')
    assert Paste.query.one().language == 'json'


@pytest.mark.parametrize('query, found', [('%', False), ('_', False), ('100%', True), ('BODY', True)])
def test_search_wildcards_are_literal(client, query, found):
    _new(client, content='plain body', title='one')
    _new(client, content='it is 100% done' if query == '100%' else 'other', title='two')
    assert (b'Found' in client.get('/search', query_string={'q': query}).data) is found


@pytest.mark.parametrize('path', ['/?page={n}', '/search?q=a&page={n}', '{url}/view/{n}', '{url}/download/{n}'])
def test_oversized_integers_give_404(app, client, path):
    app.config['PROPAGATE_EXCEPTIONS'] = False
    assert client.get(path.format(n='9' * 25, url=_new(client))).status_code == 404


@pytest.mark.parametrize('name, original', [
    ('日本語', 'attachment'), ('a.' + 'e' * 300, 'e' * 200), ('b' * 300 + '.txt', 'b' * 196 + '.txt'),
])
def test_awkward_attachment_names(client, name, original):
    from app.models import Attachment
    url = _new(client, attachments=(io.BytesIO(b'data'), name))
    att = Attachment.query.one()
    assert att.original_filename == original
    assert client.get(f'{url}/download/{att.id}').data == b'data'


def test_highlighting_loads_missing_languages_and_maps_shell_to_bash(client):
    from app.langdetect import HLJS_EXTRA_SRI
    page = client.get(_new(client, language='powershell')).data.decode()
    assert 'languages/powershell.min.js' in page and HLJS_EXTRA_SRI['powershell'] in page
    page = client.get(_new(client, language='shell')).data.decode()
    assert 'language-bash' in page and '/languages/' not in page


def test_static_files_are_served_in_maintenance_mode(client):
    from app.models import SiteSetting
    SiteSetting.set('maintenance_mode', 'true')
    assert client.get('/').status_code == 503
    assert client.get('/static/css/custom.css').status_code == 200


def test_rate_limit_ban_survives_a_concurrent_ban(app, client, monkeypatch):
    from werkzeug.exceptions import TooManyRequests

    from app.extensions import db
    from app.models import BannedIP

    real_add = db.session.add

    def racing_add(ban):
        db.session.execute(db.insert(BannedIP).values(ip_address=ban.ip_address))
        real_add(ban)

    monkeypatch.setattr(db.session, 'add', racing_add)
    with app.test_request_context('/new', method='POST', environ_base={'REMOTE_ADDR': '198.51.100.7'}):
        assert app.make_response(app.handle_user_exception(TooManyRequests())).status_code == 429


def test_url_paste_with_attachments_shows_them(client):
    url = _new(client, content='https://127.0.0.1/', title='t', attachments=(io.BytesIO(b'x'), 'notes.txt'))
    assert b'notes.txt' in client.get(url).data


@pytest.mark.parametrize('page, title', [
    ('<html><TITLE lang="en"> A &amp; B </Title>', 'A & B'), ('\u0130<title>x</title>', 'x'),
    ('<title></title>', None), ('<title>open', None), ('no title', None), ('<title' * 5000, None),
])
def test_parse_title(page, title):
    from app.utils import _parse_title
    assert _parse_title(page) == title


def test_leading_blank_line_does_not_hide_the_language(app, client):
    from app.models import Paste
    _new(client, content='\n#!/usr/bin/perl\nprint "hi";\n')
    assert Paste.query.one().language == 'perl'
