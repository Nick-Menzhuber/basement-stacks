"""Keeping the watch log current without anyone clicking anything.

Every few hours, in a background thread of the web app: pull new Trakt
history for everyone who's connected, then refresh running shows' episode
lists from TMDB (so a show coming back gets noticed). A row in
display_settings records when the last run started, so with several workers
or restarts it still runs once per interval; Trakt history ids make a
doubled run harmless anyway.
"""
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

INTERVAL = timedelta(hours=3)
CHECK_EVERY = 15 * 60          # seconds between looks at the clock
FIRST_CHECK = 60               # let the app finish starting first
KEY = 'autosync_at'

log = logging.getLogger('autosync')
_started = False
_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _claim():
    """True if it's time to run, marking the run as started."""
    from models import db, DisplaySetting
    row = db.session.get(DisplaySetting, KEY)
    try:
        last = datetime.fromisoformat(json.loads(row.value)) if row and row.value else None
    except ValueError:
        last = None
    if last and _now() - last < INTERVAL:
        return False
    if row is None:
        row = DisplaySetting(key=KEY)
        db.session.add(row)
    row.value = json.dumps(_now().isoformat())
    db.session.commit()
    return True


def run_once():
    """One pass: Trakt for each connected person, then TMDB refreshes.
    Returns a summary; problems are logged, never raised."""
    import trakt, watchlog
    from models import db
    summary = {'trakt': {}, 'shows_refreshed': 0}
    if trakt.configured():
        for who in watchlog.viewers():
            if not trakt.status(who)['connected']:
                continue
            added, page = 0, 1
            try:
                while True:
                    r = trakt.import_history(who, page=page)
                    added += r['added']
                    if r['again']:
                        continue
                    if page >= r['pages']:
                        break
                    page += 1
                summary['trakt'][who] = added
            except Exception as e:       # Trakt down, sign-in lapsed: try next time
                db.session.rollback()
                log.warning('Trakt sync for a viewer failed: %s', e)
    try:
        summary['shows_refreshed'] = watchlog.refresh_running_shows()
    except Exception as e:
        db.session.rollback()
        log.warning('Show refresh failed: %s', e)
    return summary


def _loop(app):
    time.sleep(FIRST_CHECK)
    while True:
        try:
            with app.app_context():
                from models import db
                try:
                    if _claim():
                        log.info('Watch log sync: %s', run_once())
                finally:
                    db.session.remove()
        except Exception:
            log.exception('Watch log sync failed')
        time.sleep(CHECK_EVERY)


def start(app):
    """Start the background thread once per process."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, args=(app,), name='autosync', daemon=True).start()
