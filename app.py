from flask import Flask, render_template, jsonify, request, json, Response
from sqlalchemy import case
from models import db, Release, Artist, Format, ArtistAppearance, Membership, ScreensaverPhoto
from credits import credit_parts, credit_html, credited_releases
from dotenv import load_dotenv
from datetime import date
load_dotenv()
import os
import re
import json
import unicodedata
import random

app = Flask(__name__)
# Phone photos can be big (HEIC/ProRAW); each upload is one photo
app.config['MAX_CONTENT_LENGTH'] = 40 * 1024 * 1024
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-change-in-prod')
db_url = os.environ.get('DATABASE_URL', 'postgresql://localhost/basement_stacks')
db_url = re.sub(r'^postgres://', 'postgresql://', db_url)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)

from flask_migrate import Migrate
migrate = Migrate(app, db)

with app.app_context():
    db.create_all()
    import books as _books
    _books.ensure_columns()
    import movies as _movies
    _movies.ensure_columns()

from admin import admin_bp
app.register_blueprint(admin_bp)


# The watch log keeps itself current (Trakt, TMDB) in the background. Started
# by the first request, so scripts that import the app don't start it.
@app.before_request
def _start_autosync():
    if os.environ.get('AUTOSYNC', '1') != '0':
        import autosync
        autosync.start(app)
    

def normalize_search(text):
    if not text:
        return None
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii').lower()

app.jinja_env.globals['credit_html'] = credit_html

@app.template_filter('from_json')
def from_json_filter(value):
    try:
        return json.loads(value)
    except:
        return []

@app.template_filter('clean_discogs')
def clean_discogs_markup(text):
    from discogs_markup import render
    return render(text)

@app.route('/')
def welcome():
    releases = Release.query.join(Artist).order_by(Artist.sort_name, Release.release_year).limit(10).all()
    return render_template('index.html', releases=releases, format_counts=format_counts())

# How the header names each format, in the order it lists them
FORMAT_COUNT_LABELS = [('Vinyl', 'LPs'), ('CD', 'CDs'), ('Cassette', 'tapes'), ('7"', '45s')]

def format_counts():
    """Copies on the shelf per format, e.g. [('950', 'LPs'), ...], for the header.

    Counts what the site shows (no hidden releases or artists). A release you own
    on both vinyl and CD counts once in each.
    """
    rows = db.session.query(Format.format_name, db.func.count(Format.id)) \
        .join(Release, Format.release_id == Release.id).join(Artist) \
        .filter(Release.hidden == False, Artist.hidden == False) \
        .group_by(Format.format_name).all()
    counts = dict(rows)
    return [(f'{counts[name]:,}', label) for name, label in FORMAT_COUNT_LABELS if counts.get(name)]

@app.route('/games')
def game_shelf():
    """The game shelf: every game, filtered and sorted in the browser."""
    from models import Game
    games = Game.query.filter(Game.hidden == False).order_by(Game.name).all()
    def card(g):
        shown = bar_display.game_payload(g)
        return {
        'id': g.id,
        'bgg_id': g.bgg_id,
        'name': g.name,
        'year': g.year_published,
        'publisher': g.publisher,
        'image': g.custom_image_url or g.image_url,
        'min_players': g.min_players,
        'max_players': g.max_players,
        'min_time': g.min_playtime,
        'max_time': g.max_playtime,
        'added': g.date_added.isoformat() if g.date_added else None,
        'players': shown['players'],
        'playtime': shown['playtime'],
        }
    return render_template('games.html', games=[card(g) for g in games])

@app.route('/api/releases')
def api_releases():
    page = request.args.get('page', 1, type=int)
    sort = request.args.get('sort', 'az')
    format_filter = request.args.get('format', 'all')
    per_page = 30

    query = Release.query.join(Artist).filter(Release.hidden == False, Artist.hidden == False)
    
    if format_filter != 'all':
        query = query.join(Format).filter(Format.format_name == format_filter)

    if sort == 'az':
        sort_key = case(
            (Artist.is_various_artists == True, db.func.coalesce(Release.sort_title, Release.title)),
            else_=Artist.sort_name
        )
        query = query.order_by(sort_key, Release.release_year, Release.sort_order)
    else:
        query = query.order_by(db.func.random())

    releases = query.paginate(page=page, per_page=per_page, error_out=False)

    data = [{
        'id': r.id,
        'title': r.title,
        'short_title': r.short_title,
        'artist_id': r.artist.id,
        'artist': r.artist.name,
        'credit': credit_parts(r),
        'sort_name': r.artist.sort_name,
        'cover_image_url': r.cover_image_url,
        'custom_cover_image_url': r.custom_cover_image_url,
        'release_year': r.release_year,
        'formats': [f.format_name for f in r.formats]
    } for r in releases.items]

    return jsonify({
        'releases': data,
        'has_next': releases.has_next,
        'page': page
    })

@app.route('/api/search')
def api_search():
    query = request.args.get('q', '').strip()
    scope = request.args.get('scope', 'albums')
    format_filter = request.args.get('format', 'all')

    if not query:
        return jsonify({'releases': []})

    if scope == 'years':
        q = Release.query.join(Artist)
        if format_filter != 'all':
            q = q.join(Format).filter(Format.format_name == format_filter)
    
        if query.isdigit() and len(query) == 4:
            releases = q.filter(
                Release.release_year == int(query)
            ).order_by(db.func.random()).all()
        elif query.endswith('s') and query[:-1].isdigit():
            decade_str = query[:-1]
            if len(decade_str) == 2:
                decade_start = int('19' + decade_str)
            else:
                decade_start = int(decade_str)
            releases = q.filter(
                Release.release_year >= decade_start,
                Release.release_year < decade_start + 10
            ).order_by(db.func.random()).all()
        else:
            releases = []

    elif scope == 'songs':
        releases = []
        q = Release.query.join(Artist).filter(Release.tracklist.isnot(None))
        if format_filter != 'all':
            q = q.join(Format).filter(Format.format_name == format_filter)
        tracklist_matches = q.order_by(Artist.sort_name, Release.release_year).all()
        for release in tracklist_matches:
            try:
                tracks = json.loads(release.tracklist)
                for track in tracks:
                    if query.lower() in track.get('title', '').lower():
                        releases.append(release)
                        break
            except:
                pass

    else:  # albums scope
        normalized_query = normalize_search(query)
        search_term = f'%{query}%'
        normalized_term = f'%{normalized_query}%'
        q = Release.query.join(Artist).filter(
            db.or_(
                Release.title.ilike(search_term),
                Artist.name.ilike(search_term),
                Artist.search_name.ilike(normalized_term)
            )
        )
        if format_filter != 'all':
            q = q.join(Format).filter(Format.format_name == format_filter)
        releases = q.order_by(
            case(
                (Artist.is_various_artists == True, db.func.coalesce(Release.sort_title, Release.title)),
                else_=Artist.sort_name
            ),
            Release.release_year, Release.sort_order
        ).all()

    data = [{
        'id': r.id,
        'title': r.title,
        'short_title': r.short_title,
        'artist_id': r.artist.id,
        'artist': r.artist.name,
        'credit': credit_parts(r),
        'cover_image_url': r.cover_image_url,
        'custom_cover_image_url': r.custom_cover_image_url,
        'release_year': r.release_year,
        'formats': [f.format_name for f in r.formats]
    } for r in releases]

    return jsonify({'releases': data})

@app.route('/release/<int:id>')
def release_detail(id):
    release = db.get_or_404(Release, id)
    if len(release.formats) == 1 and release.individual_tracklist:
        tracklist = json.loads(release.individual_tracklist)
    else:
        tracklist = json.loads(release.tracklist) if release.tracklist else []
    return render_template('release.html', release=release, tracklist=tracklist)

@app.route('/artist/<int:id>')
def artist_detail(id):
    artist = db.get_or_404(Artist, id)
    
    artist_ids = [artist.id] + [a.id for a in artist.aliases]
    
    releases = Release.query.filter(
        Release.artist_id.in_(artist_ids)
    ).order_by(Release.release_year, Release.sort_order).all()
    
    # Releases filed under someone else that credit this artist too
    credit_artists = [artist] + list(artist.aliases)
    collab_releases_credited = credited_releases(
        artist_ids,
        [a.discogs_artist_id for a in credit_artists if a.discogs_artist_id],
        [a.name for a in credit_artists])
    if collab_releases_credited:
        releases = sorted(releases + collab_releases_credited,
                          key=lambda r: (r.release_year or 0, r.sort_order or 0))

    appearances = ArtistAppearance.query.filter_by(artist_id=artist.id).all()
    
    from members import shown_in_band

    # Bands this artist was in, when they were in them for a record you own
    member_groups = Artist.query.join(
        Membership, Membership.group_id == Artist.id
    ).join(
        Release, Release.artist_id == Artist.id
    ).filter(
        Membership.artist_id == artist.id
    ).distinct().all()
    member_groups = [g for g in member_groups if shown_in_band(artist.id, g.id)]

    # Add collaboration releases as appearances
    collab_releases = Release.query.join(Artist).filter(
        Release.artist_id.in_([g.id for g in member_groups]),
        Release.hidden == False
    ).all() if member_groups else []

    appearance_releases = sorted(
        [a.release for a in appearances] + collab_releases,
        key=lambda r: r.release_year or 0
    )

    # Members, and what's in the stacks from them: their own records and the
    # other bands they were in (the family tree)
    members = []
    member_releases = []
    if artist.members:
        group_id = artist.id

        def member_sort_key(member_artist):
            has_releases = Release.query.filter_by(artist_id=member_artist.id, hidden=False).first() is not None
            membership = Membership.query.filter_by(artist_id=member_artist.id, group_id=group_id).first()
            begin = membership.begin_date if membership and membership.begin_date else date.max
            return (0 if has_releases else 1, begin)

        members = sorted(
            [m.artist for m in artist.members
             if not m.artist.hidden and shown_in_band(m.artist_id, artist.id)],
            key=member_sort_key
        )
        import random
        seen = {r.id for r in releases}
        for member in members:
            own = Release.query.filter_by(artist_id=member.id).filter(Release.hidden == False).all()
            other_bands = [m.group for m in Membership.query.filter(
                Membership.artist_id == member.id, Membership.group_id != artist.id).all()
                if not m.group.hidden and shown_in_band(member.id, m.group_id)]
            band_records = Release.query.filter(
                Release.artist_id.in_([g.id for g in other_bands]), Release.hidden == False
            ).all() if other_bands else []
            for r in own + band_records:
                if r.id not in seen:
                    seen.add(r.id)
                    member_releases.append((member, r))
        random.shuffle(member_releases)

    return render_template('artist.html', artist=artist, releases=releases,
                         own_artist_ids=artist_ids,
                         appearance_releases=appearance_releases, 
                         member_groups=member_groups,
                         members=members,
                         member_releases=member_releases)

def format_tracklist(fmt):
    """This copy's tracklist: saved if we have it, else fetched from Discogs once and saved."""
    if fmt.tracklist:
        try:
            return json.loads(fmt.tracklist)
        except ValueError:
            pass
    if not fmt.discogs_release_id:
        return []

    import requests
    headers = {
        'Authorization': f'Discogs token={os.getenv("DISCOGS_TOKEN")}',
        'User-Agent': 'BasementStacks/1.0'
    }
    url = f'https://api.discogs.com/releases/{fmt.discogs_release_id}'
    try:
        response = requests.get(url, headers=headers, timeout=10)
    except requests.RequestException:
        return []  # Discogs unreachable: show the page without a tracklist, try again next view
    if response.status_code != 200:
        return []

    tracklist = response.json().get('tracklist', [])
    fmt.tracklist = json.dumps(tracklist)
    db.session.commit()
    return tracklist

@app.route('/release/<int:id>/<format_slug>')
def release_detail_format(id, format_slug):
    format_map = {
        'vinyl': 'Vinyl',
        'cd': 'CD',
        'cassette': 'Cassette',
        '7inch': '7"'
    }
    format_name = format_map.get(format_slug)
    release = db.get_or_404(Release, id)
    
    fmt = Format.query.filter_by(
        release_id=release.id,
        format_name=format_name
    ).first_or_404()

    tracklist = format_tracklist(fmt)
    
    return render_template('release.html', release=release, tracklist=tracklist, active_format=format_name)

@app.route('/api/releases/count')
def api_releases_count():
    total = Release.query.join(Artist).filter(Release.hidden == False, Artist.hidden == False).count()
    per_page = 30
    total_pages = (total + per_page - 1) // per_page
    return jsonify({'total_pages': total_pages})

@app.route('/api/releases/letters')
def api_releases_letters():
    format_filter = request.args.get('format', 'all')
    
    query = Release.query.join(Artist).filter(
        Release.hidden == False,
        Artist.hidden == False
    )
    
    if format_filter != 'all':
        query = query.join(Format).filter(Format.format_name == format_filter)
    
    results = query.with_entities(
        Artist.sort_name,
        Artist.is_various_artists,
        Release.sort_title,
        Release.title
    ).all()

    letter_counts = {}
    for r in results:
        if r.is_various_artists:
            sort_name = r.sort_title or r.title or ''
        else:
            sort_name = r.sort_name or ''
        first_char = sort_name[0].upper() if sort_name else '#'
        letter = '#' if first_char.isdigit() else first_char
        letter_counts[letter] = letter_counts.get(letter, 0) + 1
    
    letter_list = sorted(letter_counts.keys(), key=lambda x: (x != '#', x))
    substantial = [k for k, v in letter_counts.items() if v >= 30]
    
    return jsonify({
        'letters': letter_list,
        'substantial': substantial
    })

@app.route('/api/releases/by-letter')
def api_releases_by_letter():
    format_filter = request.args.get('format', 'all')
    letter = request.args.get('letter', None)

    sort_key = case(
        (Artist.is_various_artists == True, db.func.coalesce(Release.sort_title, Release.title)),
        else_=Artist.sort_name
    )

    query = Release.query.join(Artist).filter(
        Release.hidden == False,
        Artist.hidden == False
    )

    if format_filter != 'all':
        query = query.join(Format).filter(Format.format_name == format_filter)

    query = query.order_by(sort_key, Release.release_year, Release.sort_order)

    if letter:
        if letter == '#':
            query = query.filter(
                db.func.left(sort_key, 1).in_(
                    [str(i) for i in range(10)]
                )
            )
        else:
            query = query.filter(
                db.func.upper(db.func.left(sort_key, 1)) == letter
            )
        
    releases = query.all()
    
    data = [{
        'id': r.id,
        'title': r.title,
        'short_title': r.short_title,
        'artist_id': r.artist.id,
        'artist': r.artist.name,
        'credit': credit_parts(r),
        'sort_name': r.artist.sort_name,
        'cover_image_url': r.cover_image_url,
        'custom_cover_image_url': r.custom_cover_image_url,
        'release_year': r.release_year,
        'formats': [f.format_name for f in r.formats]
    } for r in releases]
    
    return jsonify({'releases': data})

# =====================
# BAR TV DISPLAY
# =====================

import display as bar_display

@app.route('/display')
def display_live():
    """What the bar TV loads. Polls the server and follows the remote."""
    return render_template('display.html', live=True, preview=None)

@app.route('/display/release/<int:id>')
def display_release_preview(id):
    """Static preview of any release in the TV layout. Doesn't change the TV."""
    release = db.get_or_404(Release, id)
    import screensaver
    return render_template('display.html', live=False,
                           preview=screensaver.with_pick('release', id, bar_display.release_payload(release)))

@app.route('/display/game/<int:id>')
def display_game_preview(id):
    """Static preview of a game in the TV layout."""
    from models import Game
    game = db.get_or_404(Game, id)
    import screensaver
    return render_template('display.html', live=False,
                           preview=screensaver.with_pick('game', id, bar_display.game_payload(game)))

@app.route('/movies')
def movie_shelf():
    """The Screening Room: titles (not boxes), filtered and sorted in the browser."""
    import movies
    from models import Title, VideoItemTitle
    titles = (Title.query.filter(Title.hidden == False, Title.copies.any())
              .options(db.selectinload(Title.copies).joinedload(VideoItemTitle.item)).all())
    order = movies.ShelfOrder()
    cards = [movies.shelf_card(t, order) for t in titles]
    present = {f for c in cards for f in c['formats']}
    formats = [movies.FORMAT_SHORT[f] for f in movies.FORMATS if movies.FORMAT_SHORT[f] in present]
    # From the watch log: watched / watching, what's been watched (on the
    # shelf or streamed) and the watchlist. Never dates or names.
    import watchlog
    seen = watchlog.shelf_status()
    for c in cards:
        c['seen'] = seen.get(c['id'])
    watching = [{'id': t.id, 'name': t.name, 'poster': movies.poster(t, 'w342'),
                 'season': nxt[0] if nxt else None, 'owned': bool(t.copies),
                 'url': f'https://www.themoviedb.org/tv/{t.tmdb_id}'}
                for t, nxt in watchlog.now_watching()]
    back, unfinished = watchlog.show_rows()

    def row(title, nxt):
        return {'id': title.id, 'name': title.name, 'poster': movies.poster(title, 'w342'),
                'next': nxt, 'owned': bool(title.copies),
                'url': f'https://www.themoviedb.org/tv/{title.tmdb_id}'}
    back = [row(t, n) for t, n in back]
    unfinished = [row(t, n) for t, n in unfinished]
    watched = watchlog.public_watched()
    wanted = watchlog.public_watchlist()
    return render_template('movies.html', titles=cards, formats=formats, watching=watching,
                           watched=watched, wanted=wanted, back=back, unfinished=unfinished)

@app.route('/arcade')
def arcade():
    """The Arcade: one card per game per platform, filtered and sorted in the browser."""
    import videogames
    from models import VideoGame
    games = (VideoGame.query.filter(VideoGame.hidden == False, VideoGame.copies.any())
             .options(db.selectinload(VideoGame.copies)).all())
    cards = videogames.shelf_cards(games)
    present = {p for c in cards for p in c['platforms']}
    platforms = [p['name'] for p in videogames.PLATFORMS if p['name'] in present]
    return render_template('arcade.html', cards=cards, platforms=platforms,
                           has_digital=any(c['digital'] for c in cards))

@app.route('/display/videogame/<int:id>')
def display_videogame_preview(id):
    """Static preview of a video game in the TV layout."""
    import screensaver, videogames
    from models import VideoGame
    game = db.get_or_404(VideoGame, id)
    return render_template('display.html', live=False,
                           preview=screensaver.with_pick('videogame', id, videogames.game_payload(game)))

@app.route('/display/movie/<int:id>')
def display_movie_preview(id):
    """Static preview of a movie or show in the TV layout."""
    import movies
    from models import Title
    title = db.get_or_404(Title, id)
    import screensaver
    return render_template('display.html', live=False,
                           preview=screensaver.with_pick('title', id, movies.title_payload(title)))

@app.route('/display/book/<int:id>')
def display_book_preview(id):
    """Static preview of a book in the TV layout."""
    import screensaver
    from models import Book
    book = db.get_or_404(Book, id)
    return render_template('display.html', live=False,
                           preview=screensaver.with_pick('book', id, screensaver.book_payload(book)))

@app.route('/books/<int:id>/cover.jpg')
def book_cover(id):
    """A book's cover, for the bar TV. Hidden books stay private."""
    from models import Book
    book = Book.query.filter_by(id=id, hidden=False).first_or_404()
    if not book.cover:
        return '', 404
    response = Response(book.cover, mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'public, max-age=86400'
    return response

@app.route('/movies/<int:id>/<any(poster, thumb):size>.jpg')
def title_poster(id, size):
    """A poster we supplied for a title TMDB doesn't have. Hidden titles stay private."""
    from models import Title, TitlePoster
    Title.query.filter_by(id=id, hidden=False).first_or_404()
    p = TitlePoster.query.get_or_404(id)
    response = Response(p.thumb if size == 'thumb' else p.image, mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'public, max-age=604800'
    return response

@app.route('/books/<int:id>/thumb.jpg')
def book_thumb(id):
    """A book's small cover, for the Library page. Hidden books stay private."""
    from models import Book
    book = Book.query.filter_by(id=id, hidden=False).first_or_404()
    if not book.cover_thumb:
        return '', 404
    response = Response(book.cover_thumb, mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'public, max-age=604800'
    return response

@app.route('/library')
def library():
    """The Library: our books by category, as shelved. Where each one lives in
    the house stays in the admin tool."""
    import books
    shelf, restricted, categories = books.library_cards()
    return render_template('library.html', books=shelf, restricted=restricted, categories=categories)

@app.route('/display/photo/<int:id>')
def display_photo_preview(id):
    """Static preview of a screensaver photo in the TV layout."""
    photo = ScreensaverPhoto.query.filter_by(id=id, active=True).first_or_404()
    return render_template('display.html', live=False,
                           preview=bar_display.photo_payload(photo))

# Which deploy this is. The TV reloads itself when it changes, so it never keeps
# running old code. Railway names each deploy; locally, the page's own contents do.
def _build_id():
    for key in ('RAILWAY_DEPLOYMENT_ID', 'RAILWAY_GIT_COMMIT_SHA'):
        if os.environ.get(key):
            return os.environ[key]
    import hashlib
    with open(os.path.join(app.root_path, 'templates', 'display.html'), 'rb') as f:
        return hashlib.sha1(f.read()).hexdigest()[:12]

BUILD_ID = _build_id()
app.jinja_env.globals['BUILD_ID'] = BUILD_ID

@app.route('/api/display/current')
def api_display_current():
    response = jsonify(dict(bar_display.current_payload(), build=BUILD_ID))
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.route('/photos/<int:id>.jpg')
def screensaver_photo(id):
    # Only photos switched on are served: switching one off takes it off the web too
    photo = ScreensaverPhoto.query.filter_by(id=id, active=True).first_or_404()
    response = Response(photo.image, mimetype='image/jpeg')
    response.headers['Cache-Control'] = 'public, max-age=86400'
    response.headers['X-Robots-Tag'] = 'noindex'
    return response

@app.route('/api/display/random')
def api_display_random():
    item = bar_display.random_screensaver_item()
    # 'release' is kept for TVs still running the previous page until they reload
    response = jsonify({'item': item, 'release': item})
    response.headers['Cache-Control'] = 'no-store'
    return response

if __name__ == '__main__':
    app.run(debug=True)
