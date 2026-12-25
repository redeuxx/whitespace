import re


def _paste(client, language, content='# Title\n\n<script>alert(1)</script>'):
    response = client.post('/new', data={
        'content': content, 'language': language, 'expiry': 'never', 'visibility': 'public'})
    return client.get(response.headers['Location'])


def test_markdown_page_offers_the_rendered_view(client):
    page = _paste(client, 'markdown')
    assert b'id="md-toggle"' in page.data
    assert b'markdown-it.umd.min.js" integrity="sha512-' in page.data
    # The server only ever sends the source, escaped.
    assert b'<script>alert(1)' not in page.data
    assert b'&lt;script&gt;alert(1)' in page.data


def test_other_pages_do_not_load_the_renderer(client):
    page = _paste(client, 'python')
    assert b'md-toggle' not in page.data
    assert b'markdown-it' not in page.data


def test_paste_page_only_runs_known_scripts(client):
    first, second = _paste(client, 'markdown'), _paste(client, 'markdown')
    policy = first.headers['Content-Security-Policy']
    script_src = policy.split(';')[0]
    assert 'unsafe' not in script_src
    nonce = re.search(r"'nonce-([^']+)'", script_src)[1]
    assert f'nonce-{nonce}' not in second.headers['Content-Security-Policy']

    # Every script on the page has the nonce or a source the policy allows.
    for tag in re.findall(r'<script[^>]*>', first.text):
        src = re.search(r'src="([^"]+)"', tag)
        if src is None:
            assert f'nonce="{nonce}"' in tag
        elif not src[1].startswith('/static/'):
            assert any(src[1].startswith(allowed) for allowed in script_src.split() if allowed.startswith('https:'))
