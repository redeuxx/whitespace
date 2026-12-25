import os
import secrets
from datetime import datetime, timezone

from flask import (
    Blueprint, Response, abort, current_app, flash, g, make_response,
    redirect, render_template, request, send_from_directory,
    session, url_for,
)
from sqlalchemy import delete, update
from sqlalchemy.orm import selectinload
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db, limiter
from ..models import Attachment, Paste, SiteSetting
from ..utils import (
    EXPIRY_OPTIONS, HLJS_EXTRA_SRI, HLJS_LANGUAGES, check_banned, decrypt_content, detect_language,
    encrypt_content, extract_title, fetch_url_title, generate_slug, is_single_url,
    parse_expiry, purge_expired_pastes, remove_attachment_files, save_attachment, time_ago, time_until,
)

main_bp = Blueprint('main', __name__)


main_bp.before_request(check_banned)


@main_bp.context_processor
def inject_globals():
    from app import __version__
    return {
        'public_listing_enabled': SiteSetting.get('public_listing_enabled', 'true') == 'true',
        'time_ago': time_ago,
        'time_until': time_until,
        'max_attachments': current_app.config['MAX_ATTACHMENTS'],
        'app_version': __version__,
        'hljs_extra_sri': HLJS_EXTRA_SRI,
    }


# INDEX

@main_bp.route('/')
def index():
    public_listing = SiteSetting.get('public_listing_enabled', 'true') == 'true'
    page = request.args.get('page', 1, type=int)
    now = datetime.now(timezone.utc)

    if public_listing:
        query = Paste.query.filter(
            Paste.is_private == False,  # noqa: E712
            Paste.burn_after_read == False,  # noqa: E712
            db.or_(Paste.expires_at.is_(None), Paste.expires_at > now),
        ).options(selectinload(Paste.attachments)).order_by(Paste.created_at.desc())
        pagination = query.paginate(
            page=page,
            per_page=current_app.config['PASTES_PER_PAGE'],
            error_out=False,
        )
        pastes = pagination.items
    else:
        pagination = None
        pastes = []

    return render_template(
        'index.html',
        pastes=pastes,
        pagination=pagination,
        public_listing=public_listing,
    )


# NEW PASTE

@main_bp.route('/new', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config['RATE_LIMIT_PASTE'], methods=['POST'])
def new_paste():
    if request.method == 'POST':
        # Keep leading indentation. Browsers submit CRLF, which breaks scripts
        # fetched from the raw view.
        content = request.form.get('content', '').replace('\r\n', '\n').rstrip()
        # Multipart fields are capped by MAX_FORM_MEMORY_SIZE, urlencoded ones
        # are not: apply the same cap to both.
        if len(content) > current_app.config['MAX_FORM_MEMORY_SIZE']:
            abort(413)
        if not content:
            flash('Paste content cannot be empty.', 'danger')
            return render_template('new_paste.html', expiry_options=EXPIRY_OPTIONS,
                                   languages=HLJS_LANGUAGES, form=request.form)

        title = request.form.get('title', '').strip()[:200]
        language = request.form.get('language', '').strip()
        is_private = request.form.get('visibility') == 'private'
        password = request.form.get('password', '')
        expiry_str = request.form.get('expiry', 'never')

        if not title and not password:
            if is_single_url(content):
                title = fetch_url_title(content.strip()) or extract_title(content)
            else:
                title = extract_title(content)

        if language not in HLJS_LANGUAGES:
            language = detect_language(content.strip())

        expires_at, burn_after_read = parse_expiry(expiry_str)
        password_hash = generate_password_hash(password) if password else None

        is_url = is_single_url(content)
        slug = generate_slug()
        if password:
            content = encrypt_content(content, password, slug, current_app.config['SECRET_KEY'])

        parent_slug = request.form.get('parent_slug', '').strip() or None
        if parent_slug and not Paste.query.filter_by(slug=parent_slug).first():
            parent_slug = None

        paste = Paste(
            slug=slug,
            title=title,
            content=content,
            language=language,
            is_private=is_private,
            password_hash=password_hash,
            expires_at=expires_at,
            burn_after_read=burn_after_read,
            ip_address=request.remote_addr,
            parent_slug=parent_slug,
        )
        db.session.add(paste)
        db.session.flush()  # get paste.id before saving attachments

        files = [f for f in request.files.getlist('attachments') if f and f.filename]
        if files and burn_after_read:
            # The one view deletes the files before its links could be used.
            flash('Attachments cannot be used with "Burn after reading" and were skipped.', 'warning')
            files = []
        max_att = current_app.config['MAX_ATTACHMENTS']
        max_size = current_app.config['MAX_FILE_SIZE']
        upload_folder = current_app.config['UPLOAD_FOLDER']
        saved = 0

        for f in files:
            if saved >= max_att:
                flash(f'Maximum {max_att} attachments allowed. Some files were skipped.', 'warning')
                break
            f.seek(0, 2)
            size = f.tell()
            f.seek(0)
            if size > max_size:
                flash(
                    f'File "{f.filename}" exceeds the {max_size // (1024*1024)} MB limit and was skipped.',
                    'warning',
                )
                continue
            original, stored, file_size = save_attachment(f, upload_folder)
            att = Attachment(
                paste_id=paste.id,
                original_filename=original,
                stored_filename=stored,
                file_size=file_size,
            )
            db.session.add(att)
            saved += 1

        db.session.commit()

        # One-time tokens for the redirect below: the creator's first view does
        # not burn the paste, and does not auto-redirect a URL paste.
        if burn_after_read:
            _remember('burn_previews', paste.slug)
        if is_url:
            _remember('url_creator_views', paste.slug)
        return redirect(url_for('main.view_paste', slug=paste.slug))

    return render_template('new_paste.html', expiry_options=EXPIRY_OPTIONS,
                           languages=HLJS_LANGUAGES, form={})


# PASTE ACCESS

def _remember(key, slug, limit=20):
    """Append a slug to a session list. Bounded: browsers drop cookies over 4 KB."""
    session[key] = (session.get(key, []) + [slug])[-limit:]


def _forget(key, slug):
    """Remove a slug from a session list. Returns whether it was there."""
    slugs = session.get(key, [])
    if slug not in slugs:
        return False
    session[key] = [s for s in slugs if s != slug]
    return True


def _paste_passwords():
    """Passwords of the pastes this session unlocked, by slug, oldest first."""
    # Stored as pairs: the session's JSON sorts dict keys, which loses the order.
    return dict(session.get('paste_passwords', []))


def _get_live_paste(slug):
    """Return the paste, or 404. An expired one is deleted and gives 410."""
    paste = Paste.query.filter_by(slug=slug).first_or_404()
    if paste.is_expired:
        purge_expired_pastes()
        abort(410)
    if paste.is_password_protected or paste.burn_after_read:
        g.no_store = True
    return paste


def _is_unlocked(paste):
    return not paste.is_password_protected or paste.slug in _paste_passwords()


def _read_content(paste):
    """Return the plaintext, or None if the remembered password does not decrypt it.

    Never assign it to paste.content: the ORM would flush the plaintext back to
    the database on the next commit.
    """
    if not paste.is_password_protected:
        return paste.content
    password = _paste_passwords().get(paste.slug, '')
    try:
        return decrypt_content(paste.content, password, paste.slug, current_app.config['SECRET_KEY'])
    except Exception:
        return None


def _claim_burn(paste):
    """Delete a burn-after-read paste without committing, or 410 if another reader won.

    The first DELETE takes SQLite's write lock until commit, so a concurrent reader
    waits here, then deletes 0 rows instead of getting a second copy. Returns
    the attachment files for _finish_burn, or None if there is nothing to burn.
    HEAD never burns: it returns no content, so it is not a read.
    """
    if not paste.burn_after_read or request.method == 'HEAD':
        return None
    stored = [a.stored_filename for a in paste.attachments]
    nosync = {'synchronize_session': False}
    # Attachments first, for databases that enforce the foreign key.
    db.session.execute(
        delete(Attachment).where(Attachment.paste_id == paste.id), execution_options=nosync)
    claimed = db.session.execute(
        # The slug too: SQLite reuses the ids of deleted rows.
        delete(Paste).where(Paste.id == paste.id, Paste.slug == paste.slug),
        execution_options=nosync).rowcount
    if claimed != 1:
        db.session.rollback()
        abort(410)
    return stored


def _finish_burn(stored):
    """Commit the claim, once the response has been rendered."""
    if stored is not None:
        db.session.commit()
        remove_attachment_files(stored, current_app.config['UPLOAD_FOLDER'])


# VIEW PASTE

# CDN paths are spelled out: cdnjs as a whole also hosts libraries that would
# let injected markup run code.
_PASTE_CSP = '; '.join([
    "script-src 'self' 'nonce-{nonce}'"
    ' https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/'
    ' https://cdnjs.cloudflare.com/ajax/libs/markdown-it/15.2.1/',
    "img-src 'self' data:",
    "frame-src 'self'",
    # The highlighter runs in a worker built from the verified library source.
    "connect-src 'self' https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/",
    'worker-src blob:',
    "form-action 'self'",
    "object-src 'none'",
    "base-uri 'none'",
])


@main_bp.route('/p/<slug>', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config['RATE_LIMIT_LOGIN'], methods=['POST'],
               deduct_when=lambda response: g.get('password_failed', False))
def view_paste(slug):
    paste = _get_live_paste(slug)

    if not _is_unlocked(paste):
        if request.method == 'POST':
            pw = request.form.get('password', '')
            if check_password_hash(paste.password_hash, pw):
                session['paste_passwords'] = [*_paste_passwords().items(), (slug, pw)][-10:]
                return redirect(url_for('main.view_paste', slug=slug))
            g.password_failed = True
            flash('Incorrect password.', 'danger')
        return render_template('password.html', paste=paste)

    content = _read_content(paste)
    if content is None:
        flash('Could not decrypt paste. Please re-enter the password.', 'danger')
        session['paste_passwords'] = [
            (s, p) for s, p in _paste_passwords().items() if s != slug]
        return render_template('password.html', paste=paste)

    # An unlisted or burn parent is shown without its link or title: this page
    # may be public, and the URL is all that protects the parent.
    parent_paste = None
    if paste.parent_slug:
        parent_paste = Paste.query.filter_by(
            slug=paste.parent_slug, is_private=False, burn_after_read=False).first()

    # The creator's one-time preview does not burn or count.
    burn_preview = (paste.burn_after_read and request.method != 'HEAD'
                    and _forget('burn_previews', slug))
    stored = None
    if not burn_preview:
        stored = _claim_burn(paste)
        if not paste.burn_after_read:
            # Increment in SQL: a read-modify-write in Python loses concurrent views.
            # Committed after rendering: the write lock keeps the row in place, so
            # the page cannot pick up a new paste that reuses the id.
            counted = db.session.execute(
                update(Paste).where(Paste.id == paste.id, Paste.slug == paste.slug)
                .values(view_count=Paste.view_count + 1),
                execution_options={'synchronize_session': False}).rowcount
            if counted != 1:
                db.session.rollback()
                abort(410)

    # The redirect page has no attachment list.
    if is_single_url(content) and not paste.attachments:
        page = render_template('redirect_paste.html', paste=paste, burn_preview=burn_preview,
                               redirect_url=content.strip(),
                               is_creator=_forget('url_creator_views', slug))
    else:
        # Second line of defence for the rendered Markdown view: even if markup
        # got past the renderer, the browser would not run scripts from it.
        nonce = secrets.token_urlsafe(16)
        page = make_response(render_template(
            'view_paste.html', paste=paste, content=content, csp_nonce=nonce,
            burn_preview=burn_preview, parent_paste=parent_paste))
        page.headers['Content-Security-Policy'] = _PASTE_CSP.format(nonce=nonce)
    db.session.commit()
    _finish_burn(stored)
    return page


# RAW VIEW

@main_bp.route('/p/<slug>/raw')
def raw_paste(slug):
    paste = _get_live_paste(slug)
    content = _read_content(paste) if _is_unlocked(paste) else None
    if content is None:
        abort(403)

    _finish_burn(_claim_burn(paste))
    return Response(content, content_type='text/plain; charset=utf-8')


# FORK PASTE

@main_bp.route('/p/<slug>/fork')
def fork_paste(slug):
    paste = _get_live_paste(slug)
    content = _read_content(paste) if _is_unlocked(paste) else None
    if content is None:
        abort(403)

    stored = _claim_burn(paste)
    page = render_template(
        'new_paste.html',
        expiry_options=EXPIRY_OPTIONS,
        languages=HLJS_LANGUAGES,
        fork=paste,
        form={
            # Not pre-filled for a hidden parent: the fork is public by default.
            'title': '' if paste.is_private or paste.burn_after_read
                     else f"Fork of {paste.title or 'Untitled'}",
            'content': content,
            'language': paste.language or '',
        },
    )
    _finish_burn(stored)
    return page


def _get_attachment(paste, attachment_id):
    """Return the attachment or 404. A burn paste's files would not burn it, so never serve them."""
    if paste.burn_after_read:
        abort(404)
    return Attachment.query.filter_by(id=attachment_id, paste_id=paste.id).first_or_404()


# DOWNLOAD ATTACHMENT

@main_bp.route('/p/<slug>/download/<int:attachment_id>')
def download_attachment(slug, attachment_id):
    paste = _get_live_paste(slug)
    if not _is_unlocked(paste):
        abort(403)

    att = _get_attachment(paste, attachment_id)
    return send_from_directory(
        current_app.config['UPLOAD_FOLDER'],
        att.stored_filename,
        as_attachment=True,
        download_name=att.original_filename,
    )


# VIEW ATTACHMENT (inline, for lightbox / PDF viewer)

@main_bp.route('/p/<slug>/view/<int:attachment_id>')
def view_attachment(slug, attachment_id):
    paste = _get_live_paste(slug)
    if not _is_unlocked(paste):
        abort(403)

    att = _get_attachment(paste, attachment_id)

    ext = att.original_filename.rsplit('.', 1)[-1].lower() if '.' in att.original_filename else ''

    if ext == 'pdf':
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], att.stored_filename)
        try:
            with open(file_path, 'rb') as f:
                magic = f.read(5)
        except OSError:
            abort(404)
        if magic != b'%PDF-':
            abort(415)
        response = make_response(send_from_directory(
            current_app.config['UPLOAD_FOLDER'],
            att.stored_filename,
            as_attachment=False,
            download_name=att.original_filename,
            mimetype='application/pdf',
        ))
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    # Only render a fixed set of non-scriptable image types inline. Everything
    # else (html, svg, etc.) is forced to download so the browser never executes
    # attacker-controlled content on this origin. nosniff blocks MIME sniffing.
    INLINE_IMAGE_TYPES = {
        'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
        'gif': 'image/gif', 'webp': 'image/webp',
    }
    inline_mime = INLINE_IMAGE_TYPES.get(ext)
    response = make_response(send_from_directory(
        current_app.config['UPLOAD_FOLDER'],
        att.stored_filename,
        as_attachment=inline_mime is None,
        download_name=att.original_filename,
        mimetype=inline_mime or 'application/octet-stream',
    ))
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


# SEARCH

@main_bp.route('/search')
@limiter.limit(lambda: current_app.config['RATE_LIMIT_SEARCH'])
def search():
    query = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)
    results = None
    pagination = None

    if query and SiteSetting.get('public_listing_enabled', 'true') != 'true':
        results = []
    elif query:
        now = datetime.now(timezone.utc)
        base = Paste.query.filter(
            Paste.is_private == False,  # noqa: E712
            Paste.burn_after_read == False,  # noqa: E712
            # Never match or snippet protected pastes: content may be secret.
            Paste.password_hash.is_(None),
            db.or_(Paste.expires_at.is_(None), Paste.expires_at > now),
            db.or_(
                Paste.title.icontains(query, autoescape=True),
                Paste.content.icontains(query, autoescape=True),
            ),
        ).order_by(Paste.created_at.desc())

        pagination = base.paginate(
            page=page,
            per_page=current_app.config['PASTES_PER_PAGE'],
            error_out=False,
        )
        results = pagination.items

    return render_template('search.html', query=query, results=results, pagination=pagination)
