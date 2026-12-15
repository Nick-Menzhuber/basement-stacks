"""What the bar TV screensaver picks, and the admin controls over it.

Every shelf gets the same two controls, kept in their own tables so a new shelf
(video games, one day) needs no new columns:
  - off the screensaver: still on its shelf and in search, never on the TV
  - staff pick: featured on the TV at its own share, with whose pick it is
And one mix: how often each kind of thing comes up, set in the admin.
"""
import json
import random
from datetime import datetime, timezone

from models import (db, DisplaySetting, ScreensaverExclusion, StaffPick,
                    Release, Artist, Game, Title, Book, VideoGame)

# What can be switched off or picked. Artists can only be switched off: that
# takes all their records off the TV.
KINDS = ('release', 'artist', 'game', 'title', 'book', 'videogame')
PICKABLE = ('release', 'game', 'title', 'book', 'videogame')

# The mix: relative weights, not percentages. A kind with nothing to show sits
# out, and its share goes to the rest.
MIX_KEYS = ('records', 'photos', 'games', 'movies', 'videogames', 'books', 'picks')
DEFAULT_MIX = {'records': 35, 'photos': 20, 'games': 25, 'movies': 20, 'videogames': 15,
               'books': 10, 'picks': 10}
MIX_LABELS = {
    'records': 'Records', 'photos': 'Photos', 'games': 'Board games',
    'movies': 'Movies & TV', 'videogames': 'Video games', 'books': 'Books I’m reading',
    'picks': 'Staff picks',
}
MAX_PICKERS = 12


class ScreensaverError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _setting(key):
    row = db.session.get(DisplaySetting, key)
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def _save_setting(key, value):
    row = db.session.get(DisplaySetting, key)
    if row is None:
        row = DisplaySetting(key=key)
        db.session.add(row)
    row.value = json.dumps(value)
    db.session.commit()


# ---- Who picks ----
# Kept in the database, not the code: the repository is public.

def pickers():
    names = _setting('staff_pickers')
    return [str(n) for n in names] if isinstance(names, list) else []


def set_pickers(names):
    clean = []
    for name in names or []:
        name = str(name).strip()[:40]
        if name and name.lower() not in (n.lower() for n in clean):
            clean.append(name)
    if len(clean) > MAX_PICKERS:
        raise ScreensaverError(f'Up to {MAX_PICKERS} names')
    _save_setting('staff_pickers', clean)
    return clean


# ---- The mix ----

def mix():
    saved = _setting('screensaver_mix') or {}
    out = {}
    for key in MIX_KEYS:
        try:
            out[key] = max(0, min(100, int(saved.get(key, DEFAULT_MIX[key]))))
        except (TypeError, ValueError):
            out[key] = DEFAULT_MIX[key]
    return out


def set_mix(values):
    out = {}
    for key in MIX_KEYS:
        try:
            out[key] = max(0, min(100, int((values or {}).get(key, 0))))
        except (TypeError, ValueError):
            raise ScreensaverError('Each share should be a number from 0 to 100')
    if not any(out.values()):
        raise ScreensaverError('Give at least one thing a share')
    _save_setting('screensaver_mix', out)
    return out


# ---- Per-item flags ----

def _check(kind, item_id):
    if kind not in KINDS:
        raise ScreensaverError('Unknown kind of thing')
    try:
        return int(item_id)
    except (TypeError, ValueError):
        raise ScreensaverError('Unknown item')


def excluded_ids(kind):
    return {row.item_id for row in ScreensaverExclusion.query.filter_by(kind=kind)}


def flags():
    """Everything switched off or picked, for the admin pages: {'kind:id': {...}}."""
    out = {}
    for row in ScreensaverExclusion.query:
        out[f'{row.kind}:{row.item_id}'] = {'on': False, 'pick': None}
    for row in StaffPick.query:
        out.setdefault(f'{row.kind}:{row.item_id}', {'on': True})['pick'] = row.picker
    return out


def set_flags(kind, item_id, on=None, pick=None, clear_pick=False):
    """Switch something on or off the screensaver, or make it someone's pick.
    A pick goes on the screensaver; switching something off un-picks it."""
    item_id = _check(kind, item_id)
    exclusion = db.session.get(ScreensaverExclusion, (kind, item_id))
    staff_pick = db.session.get(StaffPick, (kind, item_id))
    if pick:
        if kind not in PICKABLE:
            raise ScreensaverError("That can't be a staff pick")
        names = pickers()
        match = next((n for n in names if n.lower() == str(pick).strip().lower()), None)
        if not match:
            raise ScreensaverError('Add that name on the Screensaver page first')
        if staff_pick is None:
            staff_pick = StaffPick(kind=kind, item_id=item_id, created_at=_now())
            db.session.add(staff_pick)
        staff_pick.picker = match
        on = True
    elif clear_pick and staff_pick is not None:
        db.session.delete(staff_pick)
        staff_pick = None
    if on is True and exclusion is not None:
        db.session.delete(exclusion)
    elif on is False:
        if exclusion is None:
            db.session.add(ScreensaverExclusion(kind=kind, item_id=item_id, created_at=_now()))
        if staff_pick is not None:
            db.session.delete(staff_pick)
    db.session.commit()
    return flags().get(f'{kind}:{item_id}', {'on': True, 'pick': None})


def forget(kind, item_id):
    """Tidy up when something is deleted."""
    ScreensaverExclusion.query.filter_by(kind=kind, item_id=item_id).delete()
    StaffPick.query.filter_by(kind=kind, item_id=item_id).delete()


# ---- Finding things ----

def _get(kind, item_id):
    model = {'release': Release, 'artist': Artist, 'game': Game, 'title': Title, 'book': Book,
             'videogame': VideoGame}[kind]
    return db.session.get(model, item_id)


def _showable(kind, item):
    """On its shelf and not switched off. (Picks are checked against this too.)"""
    if item is None or item.hidden:
        return False
    if (kind, item.id) in _excluded_pairs():
        return False
    if kind == 'release':
        artist = item.artist
        return not (artist and (artist.hidden or ('artist', artist.id) in _excluded_pairs()))
    if kind in ('title', 'videogame'):
        return bool(item.copies)
    if kind == 'book' and item.restricted:
        return False        # the Restricted Section stays behind its door
    return True


def _excluded_pairs():
    return {(row.kind, row.item_id) for row in ScreensaverExclusion.query}


def random_release():
    off = excluded_ids('release')
    off_artists = excluded_ids('artist')
    query = (Release.query.join(Artist)
             .filter(Release.hidden.isnot(True), Artist.hidden.isnot(True)))
    if off:
        query = query.filter(Release.id.notin_(off))
    if off_artists:
        query = query.filter(Release.artist_id.notin_(off_artists))
    return query.order_by(db.func.random()).first()


def random_game():
    query = Game.query.filter(Game.hidden == False)
    off = excluded_ids('game')
    if off:
        query = query.filter(Game.id.notin_(off))
    return query.order_by(db.func.random()).first()


def random_title():
    query = Title.query.filter(Title.hidden == False, Title.copies.any())
    off = excluded_ids('title')
    if off:
        query = query.filter(Title.id.notin_(off))
    return query.order_by(db.func.random()).first()


def watching_now():
    """Shows someone's on lately, from the watch log (on the shelf or streaming)."""
    import watchlog
    off = excluded_ids('title')
    return [t for t, _ in watchlog.now_watching() if t.id not in off]


def random_movie_slide():
    """Mostly the shelf; now and then whatever we're in the middle of."""
    watching = watching_now()
    if watching and random.random() < 0.3:
        return random.choice(watching)
    return random_title()


def random_videogame():
    query = VideoGame.query.filter(VideoGame.hidden == False, VideoGame.copies.any())
    off = excluded_ids('videogame')
    if off:
        query = query.filter(VideoGame.id.notin_(off))
    return query.order_by(db.func.random()).first()


def reading_now():
    """Books with a reading under way, newest start first."""
    import books
    off = excluded_ids('book')
    query = Book.query.filter(Book.hidden == False, Book.restricted == False, Book.readings.any())
    if off:
        query = query.filter(Book.id.notin_(off))
    found = [b for b in query.options(db.selectinload(Book.readings)).all()
             if books.reading_status(b) == 'reading']
    return sorted(found, key=lambda b: b.readings[-1].started or datetime.min.date(), reverse=True)


def random_book():
    found = reading_now()
    return random.choice(found) if found else None


def random_pick():
    picks = StaffPick.query.all()
    random.shuffle(picks)
    for p in picks:
        item = _get(p.kind, p.item_id)
        if _showable(p.kind, item):
            return p.kind, item
    return None


# ---- Payloads for the TV ----

def book_payload(book):
    import books
    status = books.reading_status(book)
    year = book.first_published or book.publish_year
    meta = [str(year) if year else None, book.format, f'{book.pages} pages' if book.pages else None]
    return {
        'kind': 'book',
        'id': book.id,
        'title': book.title,
        'subtitle': book.subtitle,
        'artist': book.authors or '',
        'release_year': None,
        'meta': ' · '.join(m for m in meta if m),
        'cover_image_url': f'/books/{book.id}/cover.jpg?v={book.cover_version or 0}' if book.has_cover else None,
        'reading': status == 'reading',
        'chips': [],
        'formats': [],
        'tracklist': [],
    }


def payload_for(kind, item):
    import display, movies
    if kind == 'release':
        out = display.release_payload(item)
    elif kind == 'game':
        out = display.game_payload(item)
    elif kind == 'title':
        out = movies.title_payload(item)
        if item.tmdb_type == 'tv' and item.id in {t.id for t in watching_now()}:
            out['watching'] = True
    elif kind == 'book':
        out = book_payload(item)
    elif kind == 'videogame':
        import videogames
        out = videogames.game_payload(item)
    else:
        return None
    return with_pick(kind, item.id, out)


def with_pick(kind, item_id, payload):
    """Whoever picked it gets the credit, whichever way it came up."""
    pick = db.session.get(StaffPick, (kind, item_id))
    if pick and payload is not None:
        payload['pick'] = pick.picker
    return payload


def random_item():
    """One thing for the screensaver, drawn at the mix's shares. A kind with
    nothing to show drops out and the draw goes again among the rest."""
    import photos
    weights = {k: v for k, v in mix().items() if v > 0}
    while weights:
        keys = list(weights)
        key = random.choices(keys, weights=[weights[k] for k in keys])[0]
        found = None
        if key == 'records':
            item = random_release()
            found = item and payload_for('release', item)
        elif key == 'photos':
            photo = photos.random_photo()
            found = photo and photos.photo_payload(photo)
        elif key == 'games':
            item = random_game()
            found = item and payload_for('game', item)
        elif key == 'movies':
            item = random_movie_slide()
            found = item and payload_for('title', item)
        elif key == 'videogames':
            item = random_videogame()
            found = item and payload_for('videogame', item)
        elif key == 'books':
            item = random_book()
            found = item and payload_for('book', item)
        elif key == 'picks':
            pick = random_pick()
            found = pick and payload_for(*pick)
        if found:
            return found
        del weights[key]
    return None


# ---- The admin page ----

def _summary(kind, item):
    import movies
    from credits import credit_text
    if kind == 'release':
        return {'name': item.title, 'meta': credit_text(item),
                'image': item.custom_cover_image_url or item.cover_image_url, 'shelf': 'Record'}
    if kind == 'artist':
        return {'name': item.display_name or item.name, 'meta': 'All their records',
                'image': item.image_url, 'shelf': 'Artist'}
    if kind == 'game':
        return {'name': item.name, 'meta': item.publisher or '',
                'image': item.custom_image_url or item.image_url, 'shelf': 'Board game'}
    if kind == 'title':
        return {'name': item.name, 'meta': str(item.year or ''),
                'image': movies.image(item.poster_path, 'w154'),
                'shelf': 'Movie' if item.tmdb_type == 'movie' else 'TV'}
    if kind == 'videogame':
        import videogames
        return {'name': item.name, 'meta': ', '.join(dict.fromkeys(videogames.platform_name(c.platform_id) for c in item.copies)),
                'image': videogames.cover(item.cover_image_id, 'cover_small'), 'shelf': 'Video game'}
    if kind == 'book':
        return {'name': item.title, 'meta': item.authors or '',
                'image': f'/admin/books/{item.id}/thumb.jpg?v={item.cover_version or 0}' if item.has_cover else None,
                'shelf': 'Book'}


def admin_state():
    def rows(query, extra=None):
        out = []
        for row in query:
            item = _get(row.kind, row.item_id)
            if item is None:
                continue
            entry = dict(_summary(row.kind, item), kind=row.kind, id=row.item_id,
                         preview=_preview(row.kind, row.item_id),
                         on_shelf=not item.hidden)
            if extra:
                entry.update(extra(row))
            out.append(entry)
        return out
    counts = {
        'records': random_release() is not None,
        'games': random_game() is not None,
        'movies': random_title() is not None,
        'videogames': random_videogame() is not None,
        'books': bool(reading_now()),
        'picks': random_pick() is not None,
    }
    import photos
    counts['photos'] = photos.random_photo() is not None
    return {
        'pickers': pickers(),
        'mix': mix(),
        'labels': MIX_LABELS,
        'keys': list(MIX_KEYS),
        'available': counts,
        'picks': rows(StaffPick.query.order_by(StaffPick.picker, StaffPick.created_at.desc()),
                      lambda r: {'pick': r.picker}),
        'off': rows(ScreensaverExclusion.query.order_by(ScreensaverExclusion.created_at.desc())),
        'reading': [dict(_summary('book', b), kind='book', id=b.id, preview=_preview('book', b.id))
                    for b in reading_now()],
    }


def _preview(kind, item_id):
    path = {'release': 'release', 'game': 'game', 'title': 'movie', 'book': 'book',
            'videogame': 'videogame'}.get(kind)
    return f'/display/{path}/{item_id}' if path else None
