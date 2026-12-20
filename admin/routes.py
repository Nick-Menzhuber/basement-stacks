from flask import render_template, request, redirect, url_for, session, jsonify
from functools import wraps
import os, time, re, json
from admin import admin_bp
from models import db, Release, Artist, Format, Membership

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('admin.login', next=request.path))
        return f(*args, **kwargs)
    return decorated

@admin_bp.route('/')
@login_required
def index():
    return render_template('admin/index.html')

@admin_bp.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        if request.form.get('password') == os.environ.get('ADMIN_PASSWORD'):
            session['admin_logged_in'] = True
            # Keep the phone remote signed in between visits (Flask default: 31 days)
            session.permanent = True
            next_path = request.args.get('next', '')
            if next_path.startswith('/admin') and not next_path.startswith('//'):
                return redirect(next_path)
            return redirect(url_for('admin.index'))
        error = 'Incorrect password'
    return render_template('admin/login.html', error=error)

@admin_bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('admin.login'))

from models import db, Release, Artist, Format

@admin_bp.route('/releases')
@login_required
def releases():
    return render_template('admin/releases.html')

@admin_bp.route('/api/search/releases')
@login_required
def search_releases():
    id = request.args.get('id', None)
    if id:
        r = db.get_or_404(Release, int(id))
        results = [r]
    else:
        q = request.args.get('q', '').strip()
        if not q:
            return jsonify([])
        results = Release.query.join(Artist).filter(
            db.or_(
                Release.title.ilike(f'%{q}%'),
                Artist.name.ilike(f'%{q}%')
            )
        ).order_by(Artist.sort_name, Release.release_year).limit(20).all()

    return jsonify([{
        'id': r.id,
        'title': r.title,
        'short_title': r.short_title,
        'artist': r.artist.name,
        'release_year': r.release_year,
        'format_override': r.format_override,
        'sort_title': r.sort_title,
        'sort_order': r.sort_order,
        'mood': r.mood,
        'notes': r.notes,
        'hidden': r.hidden,
        'is_customized': r.is_customized,
        'custom_cover_image_url': r.custom_cover_image_url,
        'cover_image_url': r.cover_image_url,
        'formats': [f.format_name for f in r.formats]
    } for r in results])

@admin_bp.route('/api/releases/<int:id>', methods=['PATCH'])
@login_required
def update_release(id):
    release = db.get_or_404(Release, id)
    data = request.get_json()
    
    fields = ['short_title', 'sort_title', 'sort_order', 'format_override',
              'mood', 'notes', 'hidden', 'is_customized', 'custom_cover_image_url']
    
    for field in fields:
        if field in data:
            setattr(release, field, data[field])
    
    db.session.commit()
    return jsonify({'success': True})

@admin_bp.route('/artists')
@login_required
def artists():
    return render_template('admin/artists.html')

@admin_bp.route('/api/search/artists')
@login_required
def search_artists():
    q = request.args.get('q', '').strip()
    if not q:
        return jsonify([])
    
    results = Artist.query.filter(
        db.or_(
            Artist.name.ilike(f'%{q}%'),
            Artist.sort_name.ilike(f'%{q}%')
        )
    ).order_by(Artist.sort_name).limit(20).all()
    
    return jsonify([{
        'id': a.id,
        'name': a.name,
        'display_name': a.display_name,
        'sort_name': a.sort_name,
        'birthday': a.birthday.isoformat() if a.birthday else None,
        'image_url': a.image_url,
        'custom_profile': a.custom_profile,
        'hidden': a.hidden or False,
        'is_various_artists': a.is_various_artists or False,
        'discogs_artist_id': a.discogs_artist_id,
        'musicbrainz_id': a.musicbrainz_id,
        'primary_artist_id': a.primary_artist_id,
        'primary_artist_name': a.primary_artist.name if a.primary_artist else None
    } for a in results])

@admin_bp.route('/api/artists/<int:id>', methods=['PATCH'])
@login_required
def update_artist(id):
    artist = db.get_or_404(Artist, id)
    data = request.get_json()
    
    fields = ['display_name', 'sort_name', 'custom_profile', 'birthday',
              'image_url', 'hidden', 'is_various_artists', 'primary_artist_id']
    
    for field in fields:
        if field in data:
            setattr(artist, field, data[field])
    
    db.session.commit()
    return jsonify({'success': True})

@admin_bp.route('/queue')
@login_required
def queue():
    total = Release.query.filter(
        Release.is_customized == False,
        Release.hidden == False
    ).count()
    
    releases = Release.query.join(Artist).filter(
        Release.is_customized == False,
        Release.hidden == False
    ).order_by(Release.date_added.desc()).limit(50).all()
    
    return render_template('admin/queue.html', releases=releases, total=total)

import requests as http_requests

@admin_bp.route('/api/artists/<int:id>/fetch-discogs', methods=['POST'])
@login_required
def fetch_artist_discogs(id):
    artist = db.get_or_404(Artist, id)
    
    if not artist.discogs_artist_id:
        return jsonify({'error': 'No Discogs artist ID set'}), 400
    
    token = os.environ.get('DISCOGS_TOKEN')
    headers = {
        'Authorization': f'Discogs token={token}',
        'User-Agent': 'BasementStacks/1.0'
    }
    
    url = f'https://api.discogs.com/artists/{artist.discogs_artist_id}'
    response = http_requests.get(url, headers=headers)
    
    if response.status_code != 200:
        return jsonify({'error': f'Discogs returned {response.status_code}'}), 500
    
    data = response.json()
    
    # Only update fields that are empty
    if not artist.image_url and data.get('images'):
        artist.image_url = data['images'][0].get('uri')
    if not artist.profile and data.get('profile'):
        artist.profile = data['profile']
    
    db.session.commit()
    
    return jsonify({
        'success': True,
        'image_url': artist.image_url,
        'profile': artist.profile
    })

# ---- Band members (MusicBrainz) ----
import json as _json
import members as band_members
from models import MemberSetting, MemberStint, MusicBrainzLink


def _members_state(artist):
    link = artist.mb_link
    rows = []
    for m in Membership.query.filter_by(group_id=artist.id).all():
        setting = db.session.get(MemberSetting, (artist.id, m.artist_id))
        stints = MemberStint.query.filter_by(group_id=artist.id, artist_id=m.artist_id) \
            .order_by(MemberStint.begin_year).all()
        rows.append({
            'artist_id': m.artist_id,
            'name': m.artist.display_name or m.artist.name,
            'years': ', '.join(f"{s.begin_year or '?'}–{s.end_year or ''}" for s in stints),
            'setting': setting.setting if setting else 'auto',
            'shown': band_members.shown_in_band(m.artist_id, artist.id),
            'has_records': Release.query.filter_by(artist_id=m.artist_id, hidden=False).first() is not None,
        })
    rows.sort(key=lambda r: (not r['shown'], r['name'].lower()))
    return jsonify({
        'musicbrainz_id': artist.musicbrainz_id,
        'status': link.status if link else None,
        'source': link.members_source if link else None,
        'checked_at': link.checked_at.strftime('%b %-d, %Y') if link else None,
        'candidates': _json.loads(link.candidates) if link and link.candidates else [],
        'members': rows,
    })


@admin_bp.route('/api/artists/<int:id>/members')
@login_required
def artist_members(id):
    return _members_state(db.get_or_404(Artist, id))


@admin_bp.route('/api/artists/<int:id>/fetch-musicbrainz', methods=['POST'])
@login_required
def fetch_artist_musicbrainz(id):
    """Refresh now: match if need be, then pull members."""
    artist = db.get_or_404(Artist, id)
    try:
        band_members.refresh(artist)
    except band_members.MusicBrainzUnavailable:
        db.session.rollback()
        return jsonify({'error': 'MusicBrainz is busy right now, try again in a minute'}), 503
    return _members_state(artist)


@admin_bp.route('/api/artists/<int:id>/set-musicbrainz', methods=['POST'])
@login_required
def set_artist_musicbrainz(id):
    """You picked a match (or pasted an MBID)."""
    artist = db.get_or_404(Artist, id)
    mbid = ((request.get_json(silent=True) or {}).get('mbid') or '').strip()
    if len(mbid) != 36:
        return jsonify({'error': "That isn't a MusicBrainz id"}), 400
    try:
        band_members.pick(artist, mbid)
    except band_members.MusicBrainzUnavailable:
        db.session.rollback()
        return jsonify({'error': 'MusicBrainz is busy right now, try again in a minute'}), 503
    return _members_state(artist)


@admin_bp.route('/api/artists/<int:id>/members/<int:member_id>', methods=['PUT'])
@login_required
def set_member_setting(id, member_id):
    """'auto', 'show' or 'hide' for one member of this band."""
    artist = db.get_or_404(Artist, id)
    db.get_or_404(Artist, member_id)
    value = (request.get_json(silent=True) or {}).get('setting')
    if value not in ('auto', 'show', 'hide'):
        return jsonify({'error': 'setting must be auto, show or hide'}), 400
    setting = db.session.get(MemberSetting, (id, member_id))
    if value == 'auto':
        if setting:
            db.session.delete(setting)
    else:
        if setting is None:
            setting = MemberSetting(group_id=id, artist_id=member_id, setting=value)
            db.session.add(setting)
        setting.setting = value
        if not Membership.query.filter_by(group_id=id, artist_id=member_id).first():
            db.session.add(Membership(group_id=id, artist_id=member_id))   # adding someone by hand
    db.session.commit()
    return _members_state(artist)


@admin_bp.route('/api/members/needs-pick')
@login_required
def members_needs_pick():
    links = MusicBrainzLink.query.filter_by(status='needs_pick').all()
    return jsonify([{'id': l.artist.id, 'name': l.artist.name} for l in links])


# =====================
# BAR TV REMOTE
# =====================

import display as bar_display
from models import Announcement

@admin_bp.route('/remote')
@login_required
def remote():
    return render_template('admin/remote.html')

@admin_bp.route('/api/display', methods=['POST'])
@login_required
def set_display():
    data = request.get_json(silent=True) or {}
    mode = data.get('mode')

    if mode == 'now_playing':
        try:
            release_id = int(data.get('release_id'))
        except (TypeError, ValueError):
            return jsonify({'error': 'Release ID must be a number'}), 400
        if db.session.get(Release, release_id) is None:
            return jsonify({'error': f'No release #{release_id}'}), 404
        bar_display.set_state('now_playing', {'release_id': release_id})
    elif mode == 'idle':
        bar_display.set_state('idle')
    else:
        return jsonify({'error': f'Unknown mode: {mode}'}), 400

    return jsonify(bar_display.current_payload())


def _banner_state():
    return jsonify({
        'enabled': bar_display.banner_enabled(),
        'announcements': [bar_display.announcement_dict(a) for a in bar_display.all_announcements()],
    })

def _clean_text(data):
    text = ' '.join(str(data.get('text') or '').split())
    if not text:
        return None, (jsonify({'error': 'Announcement text is empty'}), 400)
    if len(text) > bar_display.BANNER_MAX_LENGTH:
        return None, (jsonify({'error': f'Keep it under {bar_display.BANNER_MAX_LENGTH} characters'}), 400)
    return text, None

@admin_bp.route('/api/banner', methods=['GET'])
@login_required
def get_banner():
    return _banner_state()

@admin_bp.route('/api/banner', methods=['PATCH'])
@login_required
def toggle_banner():
    data = request.get_json(silent=True) or {}
    bar_display.set_banner_enabled(bool(data.get('enabled')))
    return _banner_state()

@admin_bp.route('/api/announcements', methods=['POST'])
@login_required
def add_announcement():
    text, error = _clean_text(request.get_json(silent=True) or {})
    if error:
        return error
    bar_display.add_announcement(text)
    return _banner_state()

@admin_bp.route('/api/announcements/<int:id>', methods=['PATCH'])
@login_required
def update_announcement(id):
    a = db.get_or_404(Announcement, id)
    data = request.get_json(silent=True) or {}
    if 'active' in data:
        a.active = bool(data['active'])
    if 'text' in data:
        text, error = _clean_text(data)
        if error:
            return error
        a.text = text
    db.session.commit()
    return _banner_state()

@admin_bp.route('/api/announcements/<int:id>/move', methods=['POST'])
@login_required
def move_announcement(id):
    db.get_or_404(Announcement, id)
    direction = (request.get_json(silent=True) or {}).get('direction')
    if direction not in ('up', 'down'):
        return jsonify({'error': 'direction must be up or down'}), 400
    bar_display.move_announcement(id, direction)
    return _banner_state()

@admin_bp.route('/api/announcements/<int:id>', methods=['DELETE'])
@login_required
def delete_announcement(id):
    a = db.get_or_404(Announcement, id)
    db.session.delete(a)
    db.session.commit()
    return _banner_state()


# ---- Screensaver photos ----
import photos as screensaver_photos
from flask import Response
from models import ScreensaverPhoto


@admin_bp.route('/api/photos', methods=['GET'])
@login_required
def get_photos():
    return jsonify(screensaver_photos.photos_state())

@admin_bp.route('/api/photos', methods=['PATCH'])
@login_required
def toggle_photos():
    data = request.get_json(silent=True) or {}
    screensaver_photos.set_photos_enabled(bool(data.get('enabled')))
    return jsonify(screensaver_photos.photos_state())

@admin_bp.route('/api/photos', methods=['POST'])
@login_required
def upload_photo():
    # One file per request: the remote sends a multi-select one at a time
    upload = request.files.get('photo')
    if upload is None or not upload.filename:
        return jsonify({'error': 'No photo attached'}), 400
    try:
        screensaver_photos.add_photo(upload.stream)
    except screensaver_photos.PhotoError as e:
        return jsonify({'error': f'{upload.filename}: {e}'}), 400
    return jsonify(screensaver_photos.photos_state())

@admin_bp.route('/api/photos/<int:id>', methods=['PATCH'])
@login_required
def update_photo(id):
    photo = db.get_or_404(ScreensaverPhoto, id)
    data = request.get_json(silent=True) or {}
    if 'active' in data:
        photo.active = bool(data['active'])
    db.session.commit()
    return jsonify(screensaver_photos.photos_state())

@admin_bp.route('/api/photos/<int:id>', methods=['DELETE'])
@login_required
def delete_photo(id):
    photo = db.get_or_404(ScreensaverPhoto, id)
    db.session.delete(photo)
    db.session.commit()
    return jsonify(screensaver_photos.photos_state())

@admin_bp.route('/photos/<int:id>/thumb.jpg')
@login_required
def photo_thumb(id):
    photo = db.get_or_404(ScreensaverPhoto, id)
    response = Response(photo.thumb, mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'private, max-age=31536000, immutable'
    return response

# ---- Game shelf ----
from models import Game


@admin_bp.route('/games')
@login_required
def games_admin():
    games = Game.query.order_by(Game.name).all()
    return render_template('admin/games.html', games=games)

@admin_bp.route('/api/games/<int:id>', methods=['PATCH'])
@login_required
def update_game(id):
    """Hide or show a game: off the shelf page and the TV. The BGG sync never changes this."""
    game = db.get_or_404(Game, id)
    data = request.get_json(silent=True) or {}
    if 'hidden' in data:
        game.hidden = bool(data['hidden'])
    db.session.commit()
    return jsonify({'id': game.id, 'hidden': game.hidden})


# ---- Books ----
import books as book_lookup
from models import Book


@admin_bp.route('/books')
@login_required
def books_admin():
    return render_template('admin/books.html',
                           conditions=book_lookup.CONDITIONS, formats=book_lookup.FORMATS,
                           digital_formats=book_lookup.DIGITAL_FORMATS)

@admin_bp.route('/api/books', methods=['GET'])
@login_required
def list_books():
    rows = (Book.query.options(db.selectinload(Book.readings))
            .order_by(Book.author_sort.is_(None), Book.author_sort, Book.title).all())
    locations = sorted({b.location for b in rows if b.location}, key=str.lower)
    return jsonify({'books': [book_lookup.book_dict(b) for b in rows], 'locations': locations,
                    **book_lookup.zones_state()})

def _with_copies(found):
    """Mark a lookup result with the copies we already have of it."""
    copies = book_lookup.copies_of(found.get('isbn13'), found.get('ol_work_id'))
    found['copies'] = [{'id': b.id, 'title': b.title, 'isbn13': b.isbn13, 'owned': b.owned,
                        'same_edition': bool(found.get('isbn13')) and b.isbn13 == found['isbn13']}
                       for b in copies]
    return found

@admin_bp.route('/api/books/lookup')
@login_required
def lookup_book():
    raw = request.args.get('isbn', '')
    isbn = book_lookup.normalize_isbn(raw)
    if not isbn:
        return jsonify({'error': "That isn't a valid ISBN. Check the digits, or search by title instead."}), 400
    try:
        found = book_lookup.lookup_isbn(isbn)
    except book_lookup.BookError as e:
        return jsonify({'error': str(e)}), 502
    if not found:
        return jsonify({'error': "Neither Open Library nor Google Books knows that ISBN. "
                                 "Search by title, or fill it in by hand.", 'isbn13': isbn,
                        'copies': _with_copies({'isbn13': isbn})['copies']}), 404
    found['zone_id'], found['zone_reason'] = book_lookup.suggest_zone(
        found.get('authors'), found.get('series'), found.get('height'), found.get('format'))
    return jsonify(_with_copies(found))

@admin_bp.route('/api/books/search')
@login_required
def search_books():
    title = request.args.get('title', '').strip()
    author = request.args.get('author', '').strip()
    if not title and not author:
        return jsonify({'error': 'Give a title, an author, or both'}), 400
    try:
        results = book_lookup.search(title or None, author or None)
    except book_lookup.BookError as e:
        return jsonify({'error': str(e)}), 502
    return jsonify({'results': [_with_copies(r) for r in results]})

@admin_bp.route('/api/books/work/<work_id>')
@login_required
def book_work(work_id):
    if not re.fullmatch(r'OL\d+W', work_id):
        return jsonify({'error': 'Not an Open Library work ID'}), 400
    try:
        return jsonify(book_lookup.work_details(work_id))
    except book_lookup.BookError as e:
        return jsonify({'error': str(e)}), 502

def _book_form():
    """The form arrives as JSON, or as multipart with the JSON in 'data' when a
    cover photo is attached."""
    if request.files.get('cover'):
        data = json.loads(request.form.get('data') or '{}')
        return data, request.files['cover'].stream
    return request.get_json(silent=True) or {}, None

@admin_bp.route('/api/books', methods=['POST'])
@login_required
def add_book():
    data, upload = _book_form()
    try:
        book, cover_failed = book_lookup.save_book(data, cover_upload=upload)
    except book_lookup.BookError as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400
    return jsonify({'book': book_lookup.book_dict(book), 'cover_failed': cover_failed})

@admin_bp.route('/api/books/<int:id>', methods=['PUT', 'POST'])
@login_required
def update_book(id):
    book = db.get_or_404(Book, id)
    data, upload = _book_form()
    try:
        book, cover_failed = book_lookup.save_book(data, book=book, cover_upload=upload)
    except book_lookup.BookError as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 400
    return jsonify({'book': book_lookup.book_dict(book), 'cover_failed': cover_failed})

@admin_bp.route('/api/books/<int:id>', methods=['DELETE'])
@login_required
def delete_book(id):
    book = db.get_or_404(Book, id)
    import screensaver
    screensaver.forget('book', id)
    db.session.delete(book)
    db.session.commit()
    return jsonify({'deleted': id})

@admin_bp.route('/books/<int:id>/thumb.jpg')
@login_required
def book_thumb(id):
    book = db.get_or_404(Book, id)
    if not book.cover_thumb:
        return '', 404
    response = Response(book.cover_thumb, mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'private, max-age=31536000, immutable'
    return response


# ---- Movies & TV ----
import movies as movie_lookup
from models import Title, VideoItem


@admin_bp.route('/movies')
@login_required
def movies_admin():
    return render_template('admin/movies.html', formats=movie_lookup.FORMATS, stores=movie_lookup.STORES)

def _movie_error(e, status=502):
    db.session.rollback()
    return jsonify({'error': str(e)}), status

@admin_bp.route('/api/movies/items')
@login_required
def list_video_items():
    items = (VideoItem.query.options(db.selectinload(VideoItem.contents))
             .order_by(db.func.lower(VideoItem.name)).all())
    locations = sorted({i.location for i in items if i.location}, key=str.lower)
    return jsonify({'items': [movie_lookup.item_dict(i) for i in items], 'locations': locations})

@admin_bp.route('/api/movies/search')
@login_required
def search_titles():
    kind = request.args.get('kind') if request.args.get('kind') in ('movie', 'tv') else None
    try:
        q = request.args.get('q', '')
        read = movie_lookup.read_product_title(q)
        return jsonify({'results': movie_lookup.search(q, kind), 'seasons': read['seasons']})
    except movie_lookup.MovieError as e:
        return _movie_error(e)

@admin_bp.route('/api/movies/episodes/<int:tmdb_id>/<int:season>')
@login_required
def season_episodes(tmdb_id, season):
    try:
        return jsonify({'episodes': movie_lookup.episodes(tmdb_id, season)})
    except movie_lookup.MovieError as e:
        return _movie_error(e)

@admin_bp.route('/api/movies/scan')
@login_required
def scan_video():
    upc = movie_lookup.normalize_upc(request.args.get('upc', ''))
    if not upc:
        return jsonify({'error': "That barcode doesn't check out. Try again, or search by title."}), 400
    try:
        return jsonify(movie_lookup.scan(upc))
    except movie_lookup.MovieError as e:
        return _movie_error(e)

def _owned_ids(kind):
    return {t.tmdb_id for t in Title.query.filter(Title.tmdb_type == kind, Title.copies.any()).all()}

@admin_bp.route('/api/movies/collection/<int:collection_id>')
@login_required
def movie_collection(collection_id):
    try:
        found = movie_lookup.collection(collection_id)
    except movie_lookup.MovieError as e:
        return _movie_error(e)
    if not found:
        return jsonify({'error': 'TMDB has no collection with that ID'}), 404
    owned = _owned_ids('movie')
    for part in found['parts']:
        part['owned'] = part['tmdb_id'] in owned
    return jsonify(found)

@admin_bp.route('/api/movies/details/<kind>/<int(signed=True):tmdb_id>')
@login_required
def title_details(kind, tmdb_id):
    """What the editor needs when a title is picked: a movie's collection, so the
    other films can be offered; a show's season count, for the season boxes."""
    if kind not in ('movie', 'tv'):
        return jsonify({'error': 'Unknown title type'}), 400
    existing = Title.query.filter_by(tmdb_type=kind, tmdb_id=tmdb_id).first()
    if tmdb_id < 0:      # homemade: nothing to ask TMDB
        if not existing:
            return jsonify({'error': "That homemade title isn't here any more"}), 404
        details = {'name': existing.name, 'year': existing.year, 'season_count': existing.season_count,
                   'collection_id': None, 'collection_name': None}
    try:
        if tmdb_id >= 0:
            details = movie_lookup.fetch_details(kind, tmdb_id)
    except movie_lookup.MovieError as e:
        return _movie_error(e)
    copies = []
    if existing:
        copies = [{'item_id': c.item.id, 'name': c.item.name, 'format': movie_lookup.format_label(c.item),
                   'seasons_text': movie_lookup.seasons_text(c.seasons)} for c in existing.copies]
    return jsonify({'name': details['name'], 'year': details['year'],
                    'season_count': details['season_count'],
                    'collection_id': details['collection_id'],
                    'collection_name': details['collection_name'],
                    'copies': copies})

@admin_bp.route('/api/movies/items', methods=['POST'])
@login_required
def add_video_item():
    try:
        item = movie_lookup.save_item(request.get_json(silent=True) or {})
    except movie_lookup.MovieError as e:
        return _movie_error(e, 400)
    return jsonify({'item': movie_lookup.item_dict(item)})

@admin_bp.route('/api/movies/items/<int:id>', methods=['PUT'])
@login_required
def update_video_item(id):
    item = db.get_or_404(VideoItem, id)
    try:
        item = movie_lookup.save_item(request.get_json(silent=True) or {}, item=item)
    except movie_lookup.MovieError as e:
        return _movie_error(e, 400)
    return jsonify({'item': movie_lookup.item_dict(item)})

@admin_bp.route('/api/movies/items/<int:id>', methods=['DELETE'])
@login_required
def delete_video_item(id):
    movie_lookup.delete_item(db.get_or_404(VideoItem, id))
    return jsonify({'deleted': id})

def _homemade_form():
    """JSON, or a form with a poster photo attached."""
    if request.files.get('poster'):
        return request.form.to_dict(), request.files['poster'].stream
    return request.get_json(silent=True) or request.form.to_dict(), None


@admin_bp.route('/api/movies/homemade', methods=['POST'])
@login_required
def add_homemade_title():
    """A movie or show TMDB doesn't have, entered by hand."""
    data, upload = _homemade_form()
    try:
        title = movie_lookup.save_homemade(data, poster_upload=upload)
    except movie_lookup.MovieError as e:
        return _movie_error(e, 400)
    return jsonify({'title': movie_lookup.homemade_dict(title)})


@admin_bp.route('/api/movies/homemade/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_homemade_title(id):
    title = db.get_or_404(Title, id)
    if request.method == 'GET':
        return jsonify({'title': movie_lookup.homemade_dict(title)})
    data, upload = _homemade_form()
    try:
        title = movie_lookup.save_homemade(data, title=title, poster_upload=upload)
    except movie_lookup.MovieError as e:
        return _movie_error(e, 400)
    return jsonify({'title': movie_lookup.homemade_dict(title)})


@admin_bp.route('/api/movies/titles/<int:id>', methods=['PATCH'])
@login_required
def update_title(id):
    """Hide a title from the shelf page and the TV (the kids' stuff)."""
    title = db.get_or_404(Title, id)
    data = request.get_json(silent=True) or {}
    if 'hidden' in data:
        title.hidden = bool(data['hidden'])
    db.session.commit()
    return jsonify({'id': title.id, 'hidden': title.hidden})

# Shelf order: franchises in story order, or merged (the MCU)
from models import ShelfGroup


@admin_bp.route('/movies/shelf-order')
@login_required
def shelf_order_admin():
    return render_template('admin/shelf_order.html')

@admin_bp.route('/api/movies/groups')
@login_required
def list_shelf_groups():
    return jsonify(movie_lookup.groups_state())

@admin_bp.route('/api/movies/groups', methods=['POST'])
@login_required
def add_shelf_group():
    try:
        group = movie_lookup.save_group(request.get_json(silent=True) or {})
    except movie_lookup.MovieError as e:
        return _movie_error(e, 400)
    return jsonify(dict(movie_lookup.groups_state(), saved=group.id))

@admin_bp.route('/api/movies/groups/<int:id>', methods=['PUT'])
@login_required
def update_shelf_group(id):
    group = db.get_or_404(ShelfGroup, id)
    try:
        movie_lookup.save_group(request.get_json(silent=True) or {}, group=group)
    except movie_lookup.MovieError as e:
        return _movie_error(e, 400)
    return jsonify(dict(movie_lookup.groups_state(), saved=id))

@admin_bp.route('/api/movies/groups/<int:id>', methods=['DELETE'])
@login_required
def delete_shelf_group(id):
    movie_lookup.delete_group(db.get_or_404(ShelfGroup, id))
    return jsonify(movie_lookup.groups_state())



# ---- The Arcade: video games ----
import videogames as game_lookup
from models import VideoGame, VideoGameCopy

def _game_error(e, status=502):
    db.session.rollback()
    return jsonify({'error': str(e)}), status

@admin_bp.route('/videogames')
@login_required
def videogames_admin():
    return render_template('admin/videogames.html', platforms=game_lookup.PLATFORMS)

@admin_bp.route('/api/videogames/copies')
@login_required
def list_game_copies():
    copies = (VideoGameCopy.query.join(VideoGame).options(db.contains_eager(VideoGameCopy.game))
              .order_by(VideoGame.sort_name, VideoGameCopy.platform_id).all())
    locations = sorted({c.location for c in copies if c.location}, key=str.lower)
    return jsonify({'copies': [game_lookup.copy_dict(c) for c in copies], 'locations': locations})

@admin_bp.route('/api/videogames/search')
@login_required
def search_videogames():
    platform = request.args.get('platform', type=int)
    try:
        return jsonify({'results': game_lookup.search(request.args.get('q', ''), platform)})
    except game_lookup.GameError as e:
        return _game_error(e)

@admin_bp.route('/api/videogames/scan')
@login_required
def scan_videogame():
    upc = movie_lookup.normalize_upc(request.args.get('upc', ''))
    if not upc:
        return jsonify({'error': "That barcode doesn't check out. Try again, or search by title."}), 400
    try:
        return jsonify(game_lookup.scan(upc))
    except game_lookup.GameError as e:
        return _game_error(e)

@admin_bp.route('/api/videogames/details/<int:igdb_id>')
@login_required
def videogame_details(igdb_id):
    """When a game is picked: its platforms (to offer first) and our copies of it."""
    try:
        details = game_lookup.fetch_details(igdb_id)
    except game_lookup.GameError as e:
        return _game_error(e)
    details['cover'] = game_lookup.cover(details['cover_image_id'], 'cover_big')
    details['copies'] = game_lookup.copies_of(igdb_id)
    return jsonify(details)

@admin_bp.route('/api/videogames/copies', methods=['POST'])
@login_required
def add_game_copy():
    try:
        copies = game_lookup.add_copies(request.get_json(silent=True) or {})
    except game_lookup.GameError as e:
        return _game_error(e, 400)
    return jsonify({'copies': [game_lookup.copy_dict(c) for c in copies]})

@admin_bp.route('/api/videogames/copies/<int:id>', methods=['PUT'])
@login_required
def update_game_copy(id):
    copy = db.get_or_404(VideoGameCopy, id)
    try:
        copy = game_lookup.save_copy(request.get_json(silent=True) or {}, copy=copy)
    except game_lookup.GameError as e:
        return _game_error(e, 400)
    return jsonify({'copy': game_lookup.copy_dict(copy)})

@admin_bp.route('/api/videogames/copies/<int:id>', methods=['DELETE'])
@login_required
def delete_game_copy(id):
    game_lookup.delete_copy(db.get_or_404(VideoGameCopy, id))
    return jsonify({'ok': True})

@admin_bp.route('/videogames/shelf-order')
@login_required
def videogame_order_admin():
    return render_template('admin/game_order.html')

@admin_bp.route('/api/videogames/groups')
@login_required
def list_game_groups():
    return jsonify(game_lookup.groups_state())

@admin_bp.route('/api/videogames/groups', methods=['POST'])
@login_required
def add_game_group():
    try:
        group = game_lookup.save_group(request.get_json(silent=True) or {})
    except game_lookup.GameError as e:
        return _game_error(e, 400)
    return jsonify(dict(game_lookup.groups_state(), saved=group.id))

@admin_bp.route('/api/videogames/groups/<int:id>', methods=['PUT'])
@login_required
def update_game_group(id):
    from models import GameGroup
    group = db.get_or_404(GameGroup, id)
    try:
        game_lookup.save_group(request.get_json(silent=True) or {}, group=group)
    except game_lookup.GameError as e:
        return _game_error(e, 400)
    return jsonify(dict(game_lookup.groups_state(), saved=id))

@admin_bp.route('/api/videogames/groups/<int:id>', methods=['DELETE'])
@login_required
def delete_game_group(id):
    from models import GameGroup
    game_lookup.delete_group(db.get_or_404(GameGroup, id))
    return jsonify(game_lookup.groups_state())

@admin_bp.route('/api/videogames/games/<int:id>', methods=['PATCH'])
@login_required
def update_videogame(id):
    """Hide a game from the Arcade and the TV, or refresh it from IGDB."""
    game = db.get_or_404(VideoGame, id)
    data = request.get_json(silent=True) or {}
    if 'hidden' in data:
        game.hidden = bool(data['hidden'])
    if data.get('refresh'):
        try:
            game_lookup.refresh_game(game)
        except game_lookup.GameError as e:
            return _game_error(e)
    db.session.commit()
    return jsonify({'game': game_lookup.game_dict(game)})


# ---- Screensaver: what's on it, staff picks, and the mix ----
import screensaver as tv_mix

def _screensaver_error(e):
    db.session.rollback()
    return jsonify({'error': str(e)}), 400

@admin_bp.route('/screensaver')
@login_required
def screensaver_admin():
    return render_template('admin/screensaver.html')

@admin_bp.route('/api/screensaver')
@login_required
def screensaver_state():
    return jsonify(tv_mix.admin_state())

@admin_bp.route('/api/screensaver/flags')
@login_required
def screensaver_flags():
    """For the controls on each shelf's admin page."""
    return jsonify({'flags': tv_mix.flags(), 'pickers': tv_mix.pickers()})

@admin_bp.route('/api/screensaver/item', methods=['PUT'])
@login_required
def screensaver_item():
    data = request.get_json(silent=True) or {}
    try:
        result = tv_mix.set_flags(data.get('kind'), data.get('id'),
                                  on=data.get('on') if 'on' in data else None,
                                  pick=data.get('pick') or None,
                                  clear_pick='pick' in data and not data.get('pick'))
    except tv_mix.ScreensaverError as e:
        return _screensaver_error(e)
    return jsonify(result)

@admin_bp.route('/api/screensaver/mix', methods=['PUT'])
@login_required
def screensaver_mix():
    try:
        tv_mix.set_mix(request.get_json(silent=True) or {})
    except tv_mix.ScreensaverError as e:
        return _screensaver_error(e)
    return jsonify(tv_mix.admin_state())

@admin_bp.route('/api/screensaver/pickers', methods=['PUT'])
@login_required
def screensaver_pickers():
    try:
        tv_mix.set_pickers((request.get_json(silent=True) or {}).get('names'))
    except tv_mix.ScreensaverError as e:
        return _screensaver_error(e)
    return jsonify(tv_mix.admin_state())


# ---- The watch log ----
import watchlog
import trakt
from models import Watch, WatchlistEntry


def _watch_error(e, status=400):
    return jsonify({'error': str(e)}), status


def _who():
    return watchlog.viewer(request.args.get('viewer') or (request.get_json(silent=True) or {}).get('viewer'))


@admin_bp.route('/watching')
@login_required
def watching_admin():
    return render_template('admin/watching.html')

@admin_bp.route('/api/watching')
@login_required
def watching_state():
    who = _who()
    try:
        nxt = watchlog.up_next(who)
    except movie_lookup.MovieError:
        nxt = []
    rows, more = watchlog.history(who, offset=0)
    return jsonify({'viewers': watchlog.viewers(), 'viewer': who, 'up_next': nxt,
                    'watchlist': watchlog.watchlist(who), 'history': rows, 'more': more,
                    'stats': watchlog.stats(who), 'trakt': trakt.status(who)})

@admin_bp.route('/api/watching/history')
@login_required
def watching_history():
    rows, more = watchlog.history(_who(), offset=request.args.get('offset', 0, type=int))
    return jsonify({'history': rows, 'more': more})

@admin_bp.route('/api/watching/viewers', methods=['PUT'])
@login_required
def watching_viewers():
    try:
        names = watchlog.set_viewers((request.get_json(silent=True) or {}).get('names'))
    except watchlog.WatchError as e:
        return _watch_error(e)
    return jsonify({'viewers': names})

@admin_bp.route('/api/watching/log', methods=['POST'])
@login_required
def watching_log():
    try:
        title, added = watchlog.log(request.get_json(silent=True) or {})
    except (watchlog.WatchError, movie_lookup.MovieError) as e:
        return _watch_error(e)
    return jsonify({'title': watchlog.brief(title), 'added': len(added),
                    'watches': [watchlog.watch_dict(w) for w in added]})

@admin_bp.route('/api/watching/show/<int:id>')
@login_required
def watching_show(id):
    title = db.get_or_404(Title, id)
    if title.tmdb_type != 'tv':
        return _watch_error('Not a show')
    out = dict(watchlog.brief(title), **watchlog.progress(title, _who()))
    out['stopped'] = title.id in watchlog.stopped_shows()
    db.session.commit()
    return jsonify(out)

@admin_bp.route('/api/watching/show/<int:id>/season/<int:season>')
@login_required
def watching_season(id, season):
    title = db.get_or_404(Title, id)
    try:
        return jsonify({'episodes': watchlog.season_episodes(title, season)})
    except movie_lookup.MovieError as e:
        return _watch_error(e, 502)

@admin_bp.route('/api/watching/show/<int:id>/unwatch', methods=['POST'])
@login_required
def watching_unwatch(id):
    title = db.get_or_404(Title, id)
    data = request.get_json(silent=True) or {}
    try:
        season, episode = int(data.get('season')), int(data.get('episode'))
    except (TypeError, ValueError):
        return _watch_error('Which episode?')
    watchlog.unwatch_episode(title, _who(), season, episode)
    return jsonify({'ok': True})

@admin_bp.route('/api/watching/watches/<int:id>', methods=['PATCH'])
@login_required
def watching_update(id):
    w = db.get_or_404(Watch, id)
    try:
        watchlog.update_watch(w, request.get_json(silent=True) or {})
    except watchlog.WatchError as e:
        return _watch_error(e)
    return jsonify(watchlog.watch_dict(w))

@admin_bp.route('/api/watching/watches/<int:id>', methods=['DELETE'])
@login_required
def watching_delete(id):
    watchlog.delete_watch(db.get_or_404(Watch, id))
    return jsonify({'deleted': id})

@admin_bp.route('/api/watching/watchlist', methods=['POST'])
@login_required
def watching_watchlist_add():
    try:
        watchlog.add_to_watchlist(request.get_json(silent=True) or {})
    except (watchlog.WatchError, movie_lookup.MovieError) as e:
        return _watch_error(e)
    return jsonify({'watchlist': watchlog.watchlist(_who())})

@admin_bp.route('/api/watching/watchlist/<int:id>', methods=['DELETE'])
@login_required
def watching_watchlist_remove(id):
    entry = db.get_or_404(WatchlistEntry, id)
    who = entry.viewer
    db.session.delete(entry)
    db.session.commit()
    return jsonify({'watchlist': watchlog.watchlist(who)})

def _trakt_redirect_uri():
    """Where Trakt sends you back. Railway serves https in front of plain http,
    so the scheme is set by hand off localhost. TRAKT_REDIRECT_URI overrides."""
    if os.environ.get('TRAKT_REDIRECT_URI'):
        return os.environ['TRAKT_REDIRECT_URI']
    url = url_for('admin.trakt_callback', _external=True)
    host = request.host.split(':')[0]
    if url.startswith('http://') and host not in ('localhost', '127.0.0.1'):
        url = 'https://' + url[len('http://'):]
    return url

@admin_bp.route('/trakt/connect')
@login_required
def trakt_connect():
    try:
        url, pending = trakt.start_sign_in(_who(), _trakt_redirect_uri())
    except trakt.TraktError as e:
        return redirect(url_for('admin.watching_admin', trakt_error=str(e)))
    session['trakt_pending'] = pending
    return redirect(url)

@admin_bp.route('/trakt/callback')
@login_required
def trakt_callback():
    pending = session.pop('trakt_pending', None)
    if request.args.get('error'):
        return redirect(url_for('admin.watching_admin', viewer=(pending or {}).get('who'),
                                trakt_error='Trakt sign-in was cancelled.'))
    try:
        who = trakt.finish_sign_in(pending, request.args.get('code'), request.args.get('state'))
    except trakt.TraktError as e:
        return redirect(url_for('admin.watching_admin', viewer=(pending or {}).get('who'), trakt_error=str(e)))
    return redirect(url_for('admin.watching_admin', viewer=who, trakt='connected'))

@admin_bp.route('/api/trakt/redirect-uri')
@login_required
def trakt_redirect_uri():
    return jsonify({'redirect_uri': _trakt_redirect_uri()})

@admin_bp.route('/api/trakt/disconnect', methods=['POST'])
@login_required
def trakt_disconnect():
    trakt.disconnect(_who())
    return jsonify(trakt.status(_who()))

@admin_bp.route('/api/trakt/import', methods=['POST'])
@login_required
def trakt_import():
    data = request.get_json(silent=True) or {}
    try:
        if data.get('what') == 'watchlist':
            return jsonify(trakt.import_watchlist(_who()))
        return jsonify(trakt.import_history(_who(), page=max(1, int(data.get('page') or 1)),
                                            full=bool(data.get('full'))))
    except trakt.TraktError as e:
        return _watch_error(e, 502)

@admin_bp.route('/api/watching/title', methods=['POST'])
@login_required
def watching_title():
    """A search result -> our title (made on first use), to open a show's episodes."""
    data = request.get_json(silent=True) or {}
    if data.get('tmdb_type') not in ('movie', 'tv'):
        return _watch_error('Pick a movie or show')
    try:
        title = movie_lookup.get_or_create_title(data['tmdb_type'], data.get('tmdb_id'))
        db.session.commit()
    except movie_lookup.MovieError as e:
        return _watch_error(e, 502)
    return jsonify(watchlog.brief(title))

@admin_bp.route('/watching/catch-up')
@login_required
def watching_catch_up_page():
    return render_template('admin/catch_up.html')

@admin_bp.route('/api/watching/catch-up')
@login_required
def watching_catch_up_list():
    who = _who()
    return jsonify({'viewers': watchlog.viewers(), 'viewer': who,
                    'titles': watchlog.catch_up_candidates(who)})

@admin_bp.route('/api/watching/catch-up', methods=['POST'])
@login_required
def watching_catch_up_save():
    data = request.get_json(silent=True) or {}
    ids = [i for i in (data.get('ids') or []) if str(i).isdigit()][:25]
    try:
        done = watchlog.catch_up(_who(), ids)
    except movie_lookup.MovieError as e:
        return _watch_error(e, 502)
    return jsonify({'marked': done})

@admin_bp.route('/api/watching/show/<int:id>/stop', methods=['POST'])
@login_required
def watching_stop(id):
    """Stopped watching (or not): off Up next and the site's to-finish row
    until someone watches it again."""
    title = db.get_or_404(Title, id)
    watchlog.set_stopped(title, bool((request.get_json(silent=True) or {}).get('stopped', True)))
    return jsonify({'stopped': title.id in watchlog.stopped_shows()})


# ---- Books: zones (the shelving plan) and catching up on what's been read ----

@admin_bp.route('/books/zones')
@login_required
def book_zones_page():
    return render_template('admin/book_zones.html')

@admin_bp.route('/api/books/zones')
@login_required
def book_zones_list():
    return jsonify(book_lookup.zones_state())

@admin_bp.route('/api/books/zones', methods=['PUT'])
@login_required
def book_zones_save():
    return jsonify(book_lookup.save_zones((request.get_json(silent=True) or {}).get('zones')))

@admin_bp.route('/api/books/suggest-zone')
@login_required
def book_suggest_zone():
    a = request.args
    try:
        height = float(a.get('height')) if a.get('height') else None
    except ValueError:
        height = None
    zid, why = book_lookup.suggest_zone(a.get('authors'), a.get('series'), height, a.get('format'),
                                        exclude_id=a.get('id', type=int))
    return jsonify({'zone_id': zid, 'reason': why})

@admin_bp.route('/books/already-read')
@login_required
def books_already_read_page():
    return render_template('admin/books_read.html')

@admin_bp.route('/api/books/already-read')
@login_required
def books_already_read_list():
    rows = (Book.query.options(db.selectinload(Book.readings))
            .filter(Book.owned == True).order_by(Book.author_sort, Book.title).all())
    todo = [b for b in rows if book_lookup.reading_status(b) not in ('read', 'reading')]
    return jsonify({'books': [{'id': b.id, 'title': b.title, 'authors': b.authors,
                               'year': b.first_published or b.publish_year,
                               'thumb': f'/admin/books/{b.id}/thumb.jpg?v={b.cover_version or 0}' if b.has_cover else None}
                              for b in todo]})

@admin_bp.route('/api/books/already-read', methods=['POST'])
@login_required
def books_already_read_save():
    return jsonify({'marked': book_lookup.mark_read_before((request.get_json(silent=True) or {}).get('ids') or [])})
