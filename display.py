"""Bar TV display state: what the /display page should be showing right now."""
import json
from datetime import datetime, timedelta, timezone

from models import db, Release, Artist, DisplayState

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
        'id': release.id,
        'title': release.title,
        'artist': release.artist.display_name or release.artist.name,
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
    }
