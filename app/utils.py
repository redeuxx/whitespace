import base64
import html
import http.client
import ipaddress
import os
import re
import secrets
import socket
import ssl
import string
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from werkzeug.utils import secure_filename

from .langdetect import HLJS_EXTRA_SRI, HLJS_LANGUAGES, PYGMENTS_TO_HLJS, detect_language  # noqa: F401

# Encryption format versions
_V1_PREFIX = 'enc:v1:'  # legacy: PBKDF2-SHA256 + AES-128-CBC (Fernet)
_V2_PREFIX = 'enc:v2:'  # current: Argon2id + AES-256-GCM

# Argon2id parameters - OWASP interactive profile
_ARGON2_MEMORY = 19456   # 19 MiB
_ARGON2_TIME   = 2
_ARGON2_LANES  = 1
_SALT_SIZE  = 16  # bytes
_NONCE_SIZE = 12  # bytes (96-bit GCM nonce)


def _derive_key_v2(password: str, slug: str, secret_key: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    kdf = Argon2id(
        salt=salt,
        length=32,
        iterations=_ARGON2_TIME,
        lanes=_ARGON2_LANES,
        memory_cost=_ARGON2_MEMORY,
        ad=slug.encode(),   # binds derived key to this paste's slug
        secret=None,
    )
    return kdf.derive((password + secret_key).encode())


def _derive_key_v1(password: str, slug: str, secret_key: str) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=slug.encode(), iterations=480000)
    return base64.urlsafe_b64encode(kdf.derive((password + secret_key).encode()))


def encrypt_content(content: str, password: str, slug: str, secret_key: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt = os.urandom(_SALT_SIZE)
    key = _derive_key_v2(password, slug, secret_key, salt)
    nonce = os.urandom(_NONCE_SIZE)
    # slug passed as AAD - GCM auth fails if ciphertext is moved to a different paste
    ct = AESGCM(key).encrypt(nonce, content.encode(), slug.encode())
    blob = base64.urlsafe_b64encode(salt + nonce + ct).decode()
    return _V2_PREFIX + blob


def decrypt_content(content: str, password: str, slug: str, secret_key: str) -> str:
    if content.startswith(_V2_PREFIX):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        blob  = base64.urlsafe_b64decode(content[len(_V2_PREFIX):])
        salt  = blob[:_SALT_SIZE]
        nonce = blob[_SALT_SIZE:_SALT_SIZE + _NONCE_SIZE]
        ct    = blob[_SALT_SIZE + _NONCE_SIZE:]
        key = _derive_key_v2(password, slug, secret_key, salt)
        return AESGCM(key).decrypt(nonce, ct, slug.encode()).decode()
    if content.startswith(_V1_PREFIX):
        from cryptography.fernet import Fernet
        token = content[len(_V1_PREFIX):]
        key = _derive_key_v1(password, slug, secret_key)
        return Fernet(key).decrypt(token.encode()).decode()
    return content  # unencrypted legacy paste

EXPIRY_OPTIONS = [
    ('burn', 'Burn after reading'),
    ('1h', '1 Hour'),
    ('1d', '1 Day'),
    ('1w', '1 Week'),
    ('never', 'Never'),
]


def generate_slug(length=8):
    from .models import Paste
    alphabet = string.ascii_letters + string.digits
    for _ in range(10):
        slug = ''.join(secrets.choice(alphabet) for _ in range(length))
        if not Paste.query.filter_by(slug=slug).first():
            return slug
    # Fallback with longer slug
    return secrets.token_urlsafe(12)


_SINGLE_URL_RE = re.compile(r'^https?://\S+$', re.IGNORECASE)


def is_single_url(content):
    """Return True if the paste content is exactly one HTTP/HTTPS URL."""
    return bool(_SINGLE_URL_RE.match(content.strip()))


def _resolve_safe_host(url):
    """
    Resolve the URL's hostname to a verified public IP.
    Returns (ip_str, ParseResult) or raises ValueError/OSError if unsafe.
    Callers must use the returned ip_str for the actual request to prevent
    DNS rebinding between the safety check and the fetch.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise ValueError("unsafe scheme")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("no hostname")
    ip_str = socket.getaddrinfo(hostname, None)[0][4][0]
    addr = ipaddress.ip_address(ip_str)
    # is_global also rejects carrier-grade NAT (100.64.0.0/10, used by Tailscale).
    if not addr.is_global or addr.is_multicast or addr.is_reserved:
        raise ValueError("private/reserved IP")
    return ip_str, parsed


# Title fetches run on a 2-thread pool so a slow or slow-dripping
# site can stall at most these 2 threads, never a gunicorn request thread.
# When both are stuck, new pastes just fall back to extract_title.
_title_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='url-title')


_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def _parse_title(page):
    """Return the text of the first <title>, or None.

    Plain searches: a lazy regex is quadratic on a hostile page, and holds the
    GIL, which stalls every request.
    """
    lower = page.translate(_ASCII_LOWER)  # str.lower() can change the length
    tag = lower.find('<title')
    start = lower.find('>', tag) + 1
    end = lower.find('</title>', start)
    if tag < 0 or not start or end < 0:
        return None
    return html.unescape(page[start:end].strip())[:120] or None


def fetch_url_title(url, timeout=3):
    """Fetch the <title> of a URL, waiting at most `timeout` seconds. None on failure."""
    try:
        return _title_pool.submit(_fetch_url_title, url, timeout).result(timeout=timeout)
    except TimeoutError:
        return None


def _fetch_url_title(url, timeout):
    try:
        ip_str, parsed = _resolve_safe_host(url)
    except (OSError, ValueError):
        return None
    conn = None
    try:
        if parsed.scheme == 'https':
            conn = http.client.HTTPSConnection(parsed.hostname, parsed.port, timeout=timeout,
                                               context=ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
        # Connect to the pre-verified IP to prevent DNS rebinding. The hostname
        # still goes into the Host header and the TLS certificate check.
        conn._create_connection = lambda address, *args, **kwargs: socket.create_connection(
            (ip_str, address[1]), *args, **kwargs)
        path = parsed.path or '/'
        if parsed.params:
            path += f';{parsed.params}'
        if parsed.query:
            path += f'?{parsed.query}'
        conn.request('GET', path, headers={
            'User-Agent': 'Mozilla/5.0 (compatible; Whitespace/1.0)',
        })
        resp = conn.getresponse()
        # http.client never follows redirects, whose target would skip the IP check.
        if resp.status != 200:
            return None
        # Only read the first 32 KB - the title is always in the <head>
        chunk = resp.read(32768).decode('utf-8', errors='replace')
        return _parse_title(chunk)
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        if conn is not None:
            conn.close()
    return None


def extract_title(content):
    """Extract a title from paste content."""
    if not content:
        return 'Untitled'
    _COMMENT_RE = re.compile(r'^(#|//|--|<!--|/\*\*?|\*)')
    candidates = [
        line.strip() for line in content.split('\n')
        if len(line.strip()) >= 30 and not _COMMENT_RE.match(line.strip())
    ]
    if not candidates:
        return 'Untitled'
    return candidates[0][:80]


def parse_expiry(expiry_str):
    """
    Returns (expires_at, burn_after_read).
    expires_at is a datetime or None (never).
    burn_after_read is a bool.
    """
    now = datetime.now(timezone.utc)
    if expiry_str == 'burn':
        return None, True
    elif expiry_str == '1h':
        return now + timedelta(hours=1), False
    elif expiry_str == '1d':
        return now + timedelta(days=1), False
    elif expiry_str == '1w':
        return now + timedelta(weeks=1), False
    else:  # 'never' or default
        return None, False


def check_banned():
    """before_request hook: 403 for banned client IPs, pruning expired bans."""
    from flask import abort, request
    from .extensions import db
    from .models import BannedIP
    try:
        client = ipaddress.ip_address(request.remote_addr)
    except ValueError:
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # Scans every ban (~6 us each); add a cache if bans reach 10k+.
    active, expired = [], []
    for ban in BannedIP.query.all():
        if ban.expires_at is not None and ban.expires_at.replace(tzinfo=None) <= now:
            expired.append(ban.id)
        else:
            active.append(ban.ip_address)
    if expired:
        BannedIP.query.filter(BannedIP.id.in_(expired)).delete(synchronize_session=False)
        db.session.commit()
    for entry in active:
        try:
            if client in ipaddress.ip_network(entry, strict=False):
                abort(403)
        except ValueError:
            continue


def delete_pastes(condition):
    """Delete the pastes matching a condition, with their attachments. Returns how many.

    The DELETE itself checks the condition. Deleting rows selected earlier by id
    could hit a new paste, since SQLite reuses the ids of deleted rows.
    """
    from flask import current_app
    from sqlalchemy import delete, select
    from .extensions import db
    from .models import Attachment, Paste
    in_pastes = Attachment.paste_id.in_(select(Paste.id).where(condition))
    stored = db.session.scalars(select(Attachment.stored_filename).where(in_pastes)).all()
    nosync = {'synchronize_session': False}
    db.session.execute(delete(Attachment).where(in_pastes), execution_options=nosync)
    count = db.session.execute(delete(Paste).where(condition), execution_options=nosync).rowcount
    db.session.commit()
    remove_attachment_files(stored, current_app.config['UPLOAD_FOLDER'])
    return count


def purge_expired_pastes():
    """Delete expired pastes. Returns how many."""
    from .models import Paste
    return delete_pastes(Paste.expires_at < datetime.now(timezone.utc))  # never matches NULL


def remove_attachment_files(stored_filenames, upload_folder):
    """Delete stored attachment files, ignoring ones already gone. Returns how many."""
    from flask import current_app
    count = failed = 0
    error = None
    for name in stored_filenames:
        try:
            os.remove(os.path.join(upload_folder, name))
            count += 1
        except FileNotFoundError:
            pass
        except OSError as e:
            failed += 1
            error = e
    if failed:  # one line however many; remove_orphaned_files tries again later
        current_app.logger.error('could not delete %d attachment file(s), last error: %s', failed, error)
    return count


# Names given by save_attachment. Nothing else in the folder is ever touched.
_STORED_NAME_RE = re.compile(r'[0-9a-f]{32}(\..*)?')
_ORPHAN_MIN_AGE = 24 * 60 * 60  # seconds, so uploads in progress are left alone


def remove_orphaned_files():
    """Delete day-old upload files that no paste refers to. Returns how many.

    A failed upload, a crash, or a disk error can leave them behind.
    """
    from flask import current_app
    from .extensions import db
    from .models import Attachment
    upload_folder = current_app.config['UPLOAD_FOLDER']
    cutoff = time.time() - _ORPHAN_MIN_AGE
    old = set()
    with os.scandir(upload_folder) as entries:
        for entry in entries:
            if not _STORED_NAME_RE.fullmatch(entry.name) or not entry.is_file(follow_symlinks=False):
                continue
            try:
                if entry.stat(follow_symlinks=False).st_mtime < cutoff:
                    old.add(entry.name)
            except FileNotFoundError:  # deleted by another request meanwhile
                pass
    if not old:
        return 0
    known = set(db.session.scalars(db.select(Attachment.stored_filename)))
    if not known:
        # More likely a new or wrong database than a folder full of orphans.
        return 0
    return remove_attachment_files(old - known, upload_folder)


def save_attachment(file, upload_folder):
    """Save an uploaded file and return (original_filename, stored_filename, size)."""
    # secure_filename drops non-ASCII characters, which can leave nothing. Keep
    # the end of long names, where the extension is.
    original = secure_filename(file.filename)[-200:] or 'attachment'
    ext = os.path.splitext(original)[1][:20]
    stored = secrets.token_hex(16) + ext
    path = os.path.join(upload_folder, stored)
    file.save(path)
    size = os.path.getsize(path)
    return original, stored, size


def time_ago(dt):
    """Return a human-readable time ago string."""
    if dt is None:
        return ''
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    diff = now - dt
    seconds = int(diff.total_seconds())
    if seconds < 60:
        return 'just now'
    elif seconds < 3600:
        m = seconds // 60
        return f'{m} minute{"s" if m != 1 else ""} ago'
    elif seconds < 86400:
        h = seconds // 3600
        return f'{h} hour{"s" if h != 1 else ""} ago'
    elif seconds < 86400 * 30:
        d = seconds // 86400
        return f'{d} day{"s" if d != 1 else ""} ago'
    elif seconds < 86400 * 365:
        mo = seconds // (86400 * 30)
        return f'{mo} month{"s" if mo != 1 else ""} ago'
    else:
        y = seconds // (86400 * 365)
        return f'{y} year{"s" if y != 1 else ""} ago'


def time_until(dt):
    """Return a human-readable time until string for future dates."""
    if dt is None:
        return '-'
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    seconds = int((dt - now).total_seconds())
    if seconds <= 0:
        return 'expired'
    elif seconds < 3600:
        m = seconds // 60
        return f'in {m} minute{"s" if m != 1 else ""}'
    elif seconds < 86400:
        h = seconds // 3600
        return f'in {h} hour{"s" if h != 1 else ""}'
    elif seconds < 86400 * 30:
        d = seconds // 86400
        return f'in {d} day{"s" if d != 1 else ""}'
    elif seconds < 86400 * 365:
        mo = seconds // (86400 * 30)
        return f'in {mo} month{"s" if mo != 1 else ""}'
    else:
        y = seconds // (86400 * 365)
        return f'in {y} year{"s" if y != 1 else ""}'
