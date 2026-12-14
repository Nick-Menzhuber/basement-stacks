"""Bring a Trakt history and watchlist into the watch log.

Signing in is Trakt's PKCE flow: "Connect Trakt" sends you to Trakt, you
approve, and Trakt sends you back to /admin/trakt/callback with a code that's
traded for a token. Apps made since October 2026 get only a Client ID, no
secret, and PKCE is how they sign in. If TRAKT_CLIENT_SECRET is set (older
apps) it's sent too. Each person on the viewers list can connect their own
Trakt; tokens are kept in the database.

Importing runs a page at a time from the browser, so no single request runs
long. Every Trakt history entry has its own id, so importing again (or a page
that ran out of time) never logs anything twice.
"""
import base64
import hashlib
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import requests

from models import db, Watch, WatchlistEntry, DisplaySetting
import movies
import watchlog

API = 'https://api.trakt.tv'
AUTH = 'https://auth.trakt.tv'      # every sign-in route lives here now
TIMEOUT = 15
PAGE_SIZE = 40
# Stop a page early and let the browser ask again, well inside the server's timeout
TIME_BUDGET = 18


class TraktError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _client_id():
    cid = os.environ.get('TRAKT_CLIENT_ID')
    if not cid:
        raise TraktError('TRAKT_CLIENT_ID needs to be set on the server')
    return cid


def _with_secret(body):
    """Older Trakt apps have a secret; newer ones don't, and PKCE does without."""
    secret = os.environ.get('TRAKT_CLIENT_SECRET')
    if secret:
        body['client_secret'] = secret
    return body


def configured():
    return bool(os.environ.get('TRAKT_CLIENT_ID'))


def _key(who):
    return f'trakt:{(who or "").lower()}'[:50]


def _auth(who):
    row = db.session.get(DisplaySetting, _key(who))
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def _save_auth(who, value):
    row = db.session.get(DisplaySetting, _key(who))
    if value is None:
        if row:
            db.session.delete(row)
    else:
        if row is None:
            row = DisplaySetting(key=_key(who))
            db.session.add(row)
        row.value = json.dumps(value)
    db.session.commit()


def status(who):
    auth = _auth(who)
    return {'configured': configured(), 'connected': bool(auth),
            'synced': (auth or {}).get('synced')}


def _post(path, body):
    try:
        return requests.post(f'{AUTH}{path}', json=body, timeout=TIMEOUT,
                             headers={'Content-Type': 'application/json'})
    except requests.RequestException:
        raise TraktError("Couldn't reach Trakt. Try again in a moment?")


# ---- Signing in (PKCE) ----

def start_sign_in(who, redirect_uri):
    """Where to send the browser, and what to remember until it comes back
    (kept in the signed session cookie, never sent anywhere else)."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    state = secrets.token_urlsafe(24)
    url = f'{AUTH}/oauth/authorize?' + urlencode({
        'response_type': 'code', 'client_id': _client_id(), 'redirect_uri': redirect_uri,
        'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256'})
    return url, {'state': state, 'verifier': verifier, 'who': who, 'redirect_uri': redirect_uri}


def finish_sign_in(pending, code, state):
    """Trade the code Trakt sent back for a token. Returns whose it is."""
    if not pending or not state or not secrets.compare_digest(str(state), str(pending.get('state', ''))):
        raise TraktError("That sign-in didn't start here, or it's from an old tab. Try Connect again.")
    if not code:
        raise TraktError('Trakt sent no code back. Try again?')
    r = _post('/oauth/token', _with_secret({
        'code': code, 'client_id': _client_id(), 'redirect_uri': pending['redirect_uri'],
        'grant_type': 'authorization_code', 'code_verifier': pending['verifier']}))
    if not r.ok:
        raise TraktError(f'Trakt turned down the sign-in ({r.status_code}). Is the redirect URI on the app exactly right?')
    record = _token_record(r.json())
    record['redirect_uri'] = pending['redirect_uri']
    old = _auth(pending['who']) or {}
    if old.get('synced'):
        record['synced'] = old['synced']     # reconnecting doesn't mean re-importing
    _save_auth(pending['who'], record)
    return pending['who']


def _token_record(d):
    return {'access_token': d['access_token'], 'refresh_token': d.get('refresh_token'),
            'expires_at': int(d.get('created_at') or time.time()) + int(d.get('expires_in') or 0)}


def disconnect(who):
    _save_auth(who, None)


def _refresh(who, auth):
    r = _post('/oauth/token', _with_secret({
        'refresh_token': auth.get('refresh_token'), 'client_id': _client_id(),
        'grant_type': 'refresh_token', 'redirect_uri': auth.get('redirect_uri') or 'urn:ietf:wg:oauth:2.0:oob'}))
    if not r.ok:
        _save_auth(who, None)
        raise TraktError('Trakt sign-in ran out. Connect again?')
    fresh = dict(auth, **_token_record(r.json()))
    _save_auth(who, fresh)
    return fresh


def _get(who, path, **params):
    auth = _auth(who)
    if not auth:
        raise TraktError('Connect Trakt first')
    cid = _client_id()
    if auth.get('expires_at') and auth['expires_at'] < time.time() + 60 and auth.get('refresh_token'):
        auth = _refresh(who, auth)
    for attempt in range(2):
        try:
            r = requests.get(f'{API}{path}', params=params or None, timeout=TIMEOUT, headers={
                'Content-Type': 'application/json', 'trakt-api-version': '2', 'trakt-api-key': cid,
                'Authorization': f'Bearer {auth["access_token"]}'})
        except requests.RequestException:
            raise TraktError("Couldn't reach Trakt. Try again in a moment?")
        if r.status_code == 401 and attempt == 0 and auth.get('refresh_token'):
            auth = _refresh(who, auth)
            continue
        break
    if r.status_code == 401:
        raise TraktError('Trakt sign-in ran out. Connect again?')
    if r.status_code == 429:
        raise TraktError('Trakt says slow down. Try again in a minute.')
    if not r.ok:
        raise TraktError(f'Trakt had a problem ({r.status_code}). Try again?')
    return r


# ---- Importing ----

def _when(text):
    try:
        return datetime.strptime(text[:19], '%Y-%m-%dT%H:%M:%S')
    except (TypeError, ValueError):
        return None


class _Titles:
    """TMDB lookups for one request, so a show's 60 episodes cost one."""

    def __init__(self):
        self.found = {}

    def get(self, kind, tmdb_id):
        if not tmdb_id:
            return None
        key = (kind, tmdb_id)
        if key not in self.found:
            try:
                self.found[key] = movies.get_or_create_title(kind, tmdb_id)
            except movies.MovieError as e:
                if not str(e).startswith('TMDB has no'):
                    # TMDB busy or down: stop here, and asking again picks up where this left off
                    db.session.commit()
                    raise TraktError(str(e))
                self.found[key] = None
        return self.found[key]


def import_history(who, page=1, full=False):
    """One page of history. Unless `full`, only what's newer than the last
    import is asked for. Returns counts and where to go next."""
    who = watchlog.viewer(who)
    auth = _auth(who) or {}
    params = {'page': page, 'limit': PAGE_SIZE}
    if auth.get('synced') and not full:
        # A little overlap: ids make sure nothing comes in twice
        since = datetime.fromisoformat(auth['synced']) - timedelta(days=1)
        params['start_at'] = since.strftime('%Y-%m-%dT%H:%M:%S.000Z')
    r = _get(who, '/sync/history', **params)
    items = r.json()
    pages = int(r.headers.get('X-Pagination-Page-Count') or page)
    total = int(r.headers.get('X-Pagination-Item-Count') or len(items))

    started = time.monotonic()
    ids = [i.get('id') for i in items if i.get('id')]
    have = {tid for (tid,) in db.session.query(Watch.trakt_id).filter(Watch.trakt_id.in_(ids))} if ids else set()
    titles = _Titles()
    added = skipped = missing = 0
    newest = None
    for item in items:
        if time.monotonic() - started > TIME_BUDGET:
            db.session.commit()
            return {'page': page, 'pages': pages, 'total': total, 'added': added,
                    'skipped': skipped, 'missing': missing, 'again': True}
        hid = item.get('id')
        if not hid or hid in have:
            skipped += 1
            continue
        when = _when(item.get('watched_at'))
        if item.get('type') == 'movie':
            title = titles.get('movie', ((item.get('movie') or {}).get('ids') or {}).get('tmdb'))
            season = episode = None
        elif item.get('type') == 'episode':
            title = titles.get('tv', ((item.get('show') or {}).get('ids') or {}).get('tmdb'))
            ep = item.get('episode') or {}
            season, episode = ep.get('season'), ep.get('number')
        else:
            title = None
        if title is None:
            missing += 1
            continue
        db.session.add(Watch(title=title, viewer=who, season=season, episode=episode,
                             watched_at=when, source='trakt', trakt_id=hid, created_at=_now()))
        have.add(hid)
        added += 1
        if when and (newest is None or when > newest):
            newest = when
    db.session.commit()
    # Where the next import starts from moves only once this one's last page is
    # in, so the pages of this one all ask for the same stretch
    auth = _auth(who) or auth
    if newest and newest.isoformat() > (auth.get('pending') or ''):
        auth['pending'] = newest.isoformat()
    if page >= pages and auth.get('pending'):
        auth['synced'] = max(auth['pending'], auth.get('synced') or '')
        auth.pop('pending')
    _save_auth(who, auth)
    return {'page': page, 'pages': pages, 'total': total, 'added': added,
            'skipped': skipped, 'missing': missing, 'again': False}


def import_watchlist(who):
    who = watchlog.viewer(who)
    items = _get(who, '/sync/watchlist').json()
    titles = _Titles()
    added = missing = 0
    again = False
    started = time.monotonic()
    for item in items:
        if time.monotonic() - started > TIME_BUDGET:
            again = True
            break
        kind = 'movie' if item.get('type') == 'movie' else 'tv'
        source = item.get('movie') if kind == 'movie' else item.get('show')
        title = titles.get(kind, ((source or {}).get('ids') or {}).get('tmdb'))
        if title is None:
            missing += 1
            continue
        if not WatchlistEntry.query.filter_by(title_id=title.id, viewer=who).first():
            db.session.add(WatchlistEntry(title=title, viewer=who,
                                          added_at=_when(item.get('listed_at')) or _now()))
            added += 1
    db.session.commit()
    return {'added': added, 'missing': missing, 'total': len(items), 'again': again}
