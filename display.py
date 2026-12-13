"""Bar TV display state: what the /display page should be showing right now."""
import json
import random
from datetime import datetime, timedelta, timezone

from credits import credit_text
from photos import PHOTO_SHARE, random_photo, photo_payload
from models import db, Release, Artist, Game, DisplayState, Announcement, DisplaySetting

# A "now playing" record goes stale after this long without a change, and the
# display falls back to the collection screensaver. Nobody remembers to clear it.
NOW_PLAYING_TIMEOUT = timedelta(hours=2)

MODES = ('idle', 'now_playing')


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_state():
    state = db.session.get(DisplayState, 1)
    if state is None:
        state = DisplayState(id=1, mode='idle', payload=None, updated_at=_utcnow())
        db.session.add(state)
        db.session.commit()
    return state


def set_state(mode, payload=None):
    if mode not in MODES:
        raise ValueError(f'unknown display mode: {mode}')
    state = get_state()
    state.mode = mode
    state.payload = json.dumps(payload) if payload is not None else None
    state.updated_at = _utcnow()
    db.session.commit()
    return state


def release_tracklist(release):
    raw = release.tracklist
    if len(release.formats) == 1 and release.individual_tracklist:
        raw = release.individual_tracklist
    try:
        return json.loads(raw) if raw else []
    except ValueError:
        return []


def release_payload(release):
    """Everything the TV needs to draw a release, as plain JSON."""
    return {
        'kind': 'release',
        'id': release.id,
        'title': release.title,
        'artist': credit_text(release),
        'release_year': release.release_year,
        'cover_image_url': release.custom_cover_image_url or release.cover_image_url,
        'formats': [f.format_name for f in release.formats],
        'tracklist': [
            {
                'position': t.get('position', ''),
                'title': t.get('title', ''),
                'duration': t.get('duration', ''),
                'type_': t.get('type_', 'track'),
            }
            for t in release_tracklist(release)
        ],
    }


# Share of screensaver slots that go to the game shelf (when there are games)
GAME_SHARE = 0.25
# ...and to the Screening Room (when there are movies)
MOVIE_SHARE = 0.2


def _range_text(lo, hi, unit):
    if lo and hi and lo != hi:
        return f'{lo}–{hi} {unit}'
    n = lo or hi
    return f'{n} {unit}' if n else None


def game_payload(game):
    """A game, shaped like a release so the TV can draw it with the same card."""
    players = _range_text(game.min_players, game.max_players, 'players')
    if players == '1 players':
        players = 'Solo'
    return {
        'kind': 'game',
        'id': game.id,
        'title': game.name,
        'artist': game.publisher or '',       # the line under the title
        'release_year': game.year_published,
        'cover_image_url': game.custom_image_url or game.image_url,
        'players': players,
        'playtime': _range_text(game.min_playtime, game.max_playtime, 'min'),
        'formats': [],
        'tracklist': [],
    }


def random_game():
    return Game.query.filter(Game.hidden == False).order_by(db.func.random()).first()


def random_screensaver_item():
    """Mostly records, with photos, games and movies mixed in at their shares."""
    roll = random.random()
    if roll < PHOTO_SHARE:
        photo = random_photo()
        if photo:
            return photo_payload(photo)
    elif roll < PHOTO_SHARE + GAME_SHARE:
        game = random_game()
        if game:
            return game_payload(game)
    elif roll < PHOTO_SHARE + GAME_SHARE + MOVIE_SHARE:
        import movies
        title = movies.random_title()
        if title:
            return movies.title_payload(title)
    release = random_release()
    if release:
        return release_payload(release)
    game = random_game()  # no records at all: games only
    return game_payload(game) if game else None


def random_release():
    return (
        Release.query.join(Artist)
        .filter(Release.hidden == False, Artist.hidden.isnot(True))
        .order_by(db.func.random())
        .first()
    )


def current_payload():
    """The state as the TV should see it, after applying the stale timeout."""
    state = get_state()
    mode = state.mode
    payload = json.loads(state.payload) if state.payload else {}
    release = None

    if mode == 'now_playing':
        release = db.session.get(Release, payload.get('release_id'))
        if release is None or _utcnow() - state.updated_at > NOW_PLAYING_TIMEOUT:
            mode = 'idle'
            release = None

    return {
        'mode': mode,
        # The display redraws whenever this changes. Including the mode means the
        # timeout flipping to idle also counts as a change.
        'version': f'{mode}:{state.updated_at.isoformat()}',
        'release': release_payload(release) if release else None,
        # Handled separately on the TV, so editing the banner doesn't reshuffle
        # the screensaver.
        'banner': banner_payload(),
    }


# ---------------------
# Screensaver banner
# ---------------------

BANNER_MAX_LENGTH = 300


def banner_enabled():
    setting = db.session.get(DisplaySetting, 'banner_enabled')
    return setting is not None and setting.value == '1'


def set_banner_enabled(enabled):
    setting = db.session.get(DisplaySetting, 'banner_enabled')
    if setting is None:
        setting = DisplaySetting(key='banner_enabled')
        db.session.add(setting)
    setting.value = '1' if enabled else '0'
    db.session.commit()


def _saved_order():
    setting = db.session.get(DisplaySetting, 'announcement_order')
    try:
        return json.loads(setting.value) if setting and setting.value else []
    except ValueError:
        return []


def _save_order(ids):
    setting = db.session.get(DisplaySetting, 'announcement_order')
    if setting is None:
        setting = DisplaySetting(key='announcement_order')
        db.session.add(setting)
    setting.value = json.dumps(ids)


def all_announcements():
    """In the order set on the remote. Ones added since go at the end, oldest first.

    The order lives in display_settings rather than a column on announcements, so
    it needed no change to a table production already has.
    """
    position = {id_: i for i, id_ in enumerate(_saved_order())}
    items = Announcement.query.order_by(Announcement.created_at, Announcement.id).all()
    return sorted(items, key=lambda a: position.get(a.id, len(position)))


def move_announcement(announcement_id, direction):
    ids = [a.id for a in all_announcements()]
    i = ids.index(announcement_id)
    j = i - 1 if direction == 'up' else i + 1
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
    _save_order(ids)  # also drops ids of deleted announcements
    db.session.commit()


def announcement_dict(a):
    return {'id': a.id, 'text': a.text, 'active': a.active}


def banner_payload():
    """What the TV shows: the active lines, only if the banner is switched on."""
    enabled = banner_enabled()
    items = [a.text for a in all_announcements() if a.active] if enabled else []
    return {'enabled': enabled and bool(items), 'items': items}


def add_announcement(text):
    a = Announcement(text=text, active=True, created_at=_utcnow())
    db.session.add(a)
    db.session.commit()
    return a
