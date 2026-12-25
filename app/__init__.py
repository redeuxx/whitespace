import os
import threading
import time
import tomllib
from pathlib import Path

from flask import Flask, g, render_template, request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import ObjectDeletedError
from flask.sessions import SecureCookieSessionInterface

def _read_version():
    pyproject = Path(__file__).parent.parent / "pyproject.toml"
    with open(pyproject, "rb") as f:
        return tomllib.load(f)["project"]["version"]

__version__ = _read_version()
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config
from .extensions import csrf, db, limiter, login_manager, migrate


# Values published in this repo: anyone can forge a session signed with them.
_PUBLISHED_SECRET_KEYS = {
    'dev-secret-key-change-me', 'change-me-to-a-long-random-string', '<long-random-string>',
}


class SessionInterface(SecureCookieSessionInterface):
    """Marks the cookie Secure on HTTPS requests, so plain-HTTP installs still work."""

    def get_cookie_secure(self, app):
        return request.is_secure or super().get_cookie_secure(app)


# How often expired pastes and leftover upload files are deleted.
PURGE_INTERVAL = 300  # seconds


def create_app(config_class=Config):
    app = Flask(__name__)
    app.session_interface = SessionInterface()
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config.from_object(config_class)
    if not app.config['SECRET_KEY'] or app.config['SECRET_KEY'] in _PUBLISHED_SECRET_KEYS:
        app.logger.warning(
            'SECRET_KEY is empty (logins fail) or a published placeholder (anyone can forge '
            'a session). Set a long random value in .env. Existing password-protected pastes '
            'are encrypted with the old value and cannot be opened after the change.')

    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

    # Init extensions
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    limiter.init_app(app)
    csrf.init_app(app)

    # Register blueprints
    from .routes.main import main_bp
    from .routes.admin import admin_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp, url_prefix='/admin')

    # Seed default settings (tables are created via flask db upgrade)
    with app.app_context():
        from sqlalchemy import inspect as sa_inspect
        if sa_inspect(db.engine).has_table('site_settings'):
            _seed_settings()

    # Human-friendly display names for internal highlight.js language identifiers
    _LANG_DISPLAY = {
        'x86asm': 'Assembly',
        'nasm':   'Assembly',
        'plaintext': 'Plain Text',
        'csharp': 'C#',
        'cpp':    'C++',
        'typescript': 'TypeScript',
        'javascript': 'JavaScript',
        'dockerfile': 'Dockerfile',
        'makefile': 'Makefile',
        'powershell': 'PowerShell',
    }

    @app.template_filter('lang_display')
    def lang_display_filter(lang):
        if not lang:
            return ''
        return _LANG_DISPLAY.get(lang, lang.capitalize())

    # Browsers and proxies cache static files for hours. A new URL per file
    # version keeps pages from running with an older script or stylesheet.
    @app.url_defaults
    def add_static_version(endpoint, values):
        if endpoint == 'static' and values.get('filename'):
            try:
                values.setdefault('v', int(os.path.getmtime(
                    os.path.join(app.static_folder, values['filename']))))
            except OSError:
                pass

    # App-level context processor so error pages get the same globals as normal pages
    @app.context_processor
    def inject_globals():
        from .models import SiteSetting
        return {
            'site_name': SiteSetting.get('site_name', 'Whitespace'),
            'site_description': SiteSetting.get('site_description', 'A simple, clean pastebin.'),
        }

    # Container health probe. Registered on the app, not main_bp, so IP bans
    # do not apply, and skipped by maintenance mode below.
    @app.route('/healthz')
    def healthz():
        from sqlalchemy import text
        try:
            db.session.execute(text('SELECT 1'))
        except Exception:
            app.logger.exception('health check failed')
            db.session.rollback()
            return 'database unavailable', 503, {'Content-Type': 'text/plain'}
        return 'ok', 200, {'Content-Type': 'text/plain'}

    # Expired pastes and leftover upload files are deleted by whichever request
    # comes first after the interval. The container health probe makes one every
    # 30 seconds, so this also runs on an idle site.
    purge_lock = threading.Lock()
    next_purge = time.monotonic() + PURGE_INTERVAL

    @app.before_request
    def purge_expired():
        nonlocal next_purge
        if time.monotonic() < next_purge or not purge_lock.acquire(blocking=False):
            return
        try:
            next_purge = time.monotonic() + PURGE_INTERVAL
            from .utils import purge_expired_pastes, remove_orphaned_files
            count = purge_expired_pastes()
            if count:
                app.logger.warning('deleted %d expired paste(s)', count)
            count = remove_orphaned_files()
            if count:
                app.logger.warning('deleted %d upload file(s) without a paste', count)
        except Exception:  # never fail the visitor's request over this
            db.session.rollback()
            app.logger.exception('could not clean up expired pastes and upload files')
        finally:
            purge_lock.release()

    # Maintenance mode middleware
    @app.before_request
    def check_maintenance():
        if request.path == '/healthz':
            return
        from .models import SiteSetting
        if SiteSetting.get('maintenance_mode', 'false') == 'true':
            from flask_login import current_user
            if not current_user.is_authenticated:
                # /static too, or this page and the admin login have no styling.
                if not request.path.startswith(('/admin', '/static/')):
                    return render_template('maintenance.html'), 503

    @app.after_request
    def set_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        # SAMEORIGIN, not DENY: the PDF viewer is an iframe on the paste page.
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        # Paste URLs are the only secret of an unlisted paste.
        response.headers.setdefault('Referrer-Policy', 'same-origin')
        if g.get('no_store') or request.blueprint == 'admin':
            response.headers['Cache-Control'] = 'no-store'
        return response

    # Custom error pages
    @app.errorhandler(403)
    def forbidden(e):
        return render_template('errors/403.html'), 403

    # Page numbers and ids in URLs can exceed SQLite's 64-bit integers.
    @app.errorhandler(OverflowError)
    @app.errorhandler(404)
    def not_found(e):
        return render_template('errors/404.html'), 404

    # A paste can expire and be deleted while its page renders.
    @app.errorhandler(ObjectDeletedError)
    @app.errorhandler(410)
    def gone(e):
        return render_template('errors/410.html'), 410

    @app.errorhandler(429)
    def too_many_requests(e):
        from .models import BannedIP, utcnow
        from .extensions import db
        from flask_limiter.util import get_remote_address
        from datetime import timedelta

        # Only paste spam bans. Any other site can make a visitor's browser send
        # GETs to /search (image tags), and mistyped passwords must not lock the
        # admin out of the page that lifts bans.
        ip = get_remote_address()
        if ip and request.endpoint == 'main.new_paste':
            existing = BannedIP.query.filter_by(ip_address=ip).first()
            if not existing:
                expires_at = utcnow() + timedelta(days=1)
                ban = BannedIP(
                    ip_address=ip,
                    reason="Automatic ban: Rate limit exceeded",
                    expires_at=expires_at
                )
                db.session.add(ban)
                try:
                    db.session.commit()
                except IntegrityError:  # a concurrent request banned it first
                    db.session.rollback()

        return render_template('errors/429.html'), 429

    @app.errorhandler(500)
    def internal_error(e):
        db.session.rollback()
        return render_template('errors/500.html'), 500

    return app


def _seed_settings():
    from .models import SiteSetting
    defaults = {
        'site_name': 'Whitespace',
        'site_description': 'A simple, clean pastebin.',
        'public_listing_enabled': 'true',
        'maintenance_mode': 'false',
    }
    for key, value in defaults.items():
        if SiteSetting.query.filter_by(key=key).first() is None:
            db.session.add(SiteSetting(key=key, value=value))
    db.session.commit()
