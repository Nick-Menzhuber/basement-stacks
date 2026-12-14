"""The watch log: what we've watched, when and by whom, TV progress and the
watchlist.

Names of who's watching are kept in the database, not the code (the repository
is public). With one name on the list there's nothing to choose: every watch is
theirs. The public site only ever sees shelf-level facts (watched, watching);
dates and the log itself stay in the admin tool.
"""
import json
from datetime import datetime, timedelta, timezone

from models import db, Title, Watch, WatchlistEntry, TvSeason, DisplaySetting, VideoItemTitle
import movies

MAX_VIEWERS = 8
# A show counts as "now watching" while someone's watched it this recently
NOW_WATCHING_DAYS = 30
# ...but once caught up, only this long: watching weekly keeps a show on, and
# a finished season drops off
CAUGHT_UP_DAYS = 10
# and stays in the admin's Up Next this long
UP_NEXT_DAYS = 180
# How old a show's season list can get before TMDB is asked again
SEASONS_STALE_DAYS = 3


class WatchError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---- Who's watching ----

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


def viewers():
    names = _setting('viewers')
    return [str(n) for n in names] if isinstance(names, list) else []


def set_viewers(names):
    """The first name is the default. A renamed person keeps their history."""
    clean = []
    for name in names or []:
        name = str(name).strip()[:40]
        if name and name.lower() not in (n.lower() for n in clean):
            clean.append(name)
    if len(clean) > MAX_VIEWERS:
        raise WatchError(f'Up to {MAX_VIEWERS} names')
    old = viewers()
    # Same spot, new spelling: carry their log over
    for before, after in zip(old, clean):
        if before != after and before not in clean:
            Watch.query.filter_by(viewer=before).update({'viewer': after})
            WatchlistEntry.query.filter_by(viewer=before).update({'viewer': after})
    _save_setting('viewers', clean)
    db.session.commit()
    return clean


def viewer(name=None):
    """The name to log under: the one asked for if it's on the list, else the default."""
    names = viewers()
    if name:
        for n in names:
            if n.lower() == str(name).strip().lower():
                return n
    return names[0] if names else None


# ---- Shows' seasons ----

def seasons(title, refresh=True):
    """A show's seasons, refreshed from TMDB if they're missing or getting old."""
    if title.tmdb_type != 'tv':
        return []
    stale = not title.updated_at or title.updated_at < _now() - timedelta(days=SEASONS_STALE_DAYS)
    if refresh and (stale or not title.tv_seasons):
        try:
            movies.refresh_title(title)
            db.session.flush()
        except movies.MovieError:
            pass
    return title.tv_seasons


def aired_episodes(title, refresh=True):
    return [(s.season, e) for s in seasons(title, refresh) for e in range(1, s.episode_count + 1)]


# ---- Logging ----

def parse_when(value):
    """'now', 'unknown' or 'YYYY-MM-DD' -> a UTC datetime or None. A day
    without a time is logged at noon, so no time zone moves it to another day."""
    if not value or value == 'now':
        return _now()
    if value == 'unknown':
        return None
    try:
        day = datetime.strptime(str(value)[:10], '%Y-%m-%d')
    except ValueError:
        raise WatchError("That date doesn't look right")
    if day.date() > _now().date() + timedelta(days=1):
        raise WatchError("That's in the future")
    return day.replace(hour=12)


def _title_for(data):
    if data.get('title_id'):
        title = db.session.get(Title, int(data['title_id']))
        if not title:
            raise WatchError('No such title')
        return title
    kind = data.get('tmdb_type')
    if kind not in ('movie', 'tv') or not data.get('tmdb_id'):
        raise WatchError('Pick a movie or show')
    try:
        return movies.get_or_create_title(kind, data['tmdb_id'])
    except movies.MovieError as e:
        raise WatchError(str(e))


def _watched_set(title, who):
    rows = (db.session.query(Watch.season, Watch.episode)
            .filter(Watch.title_id == title.id, Watch.viewer == who, Watch.season.isnot(None)))
    return {(s, e) for s, e in rows}


def log(data):
    """Log a watch. data: {tmdb_type+tmdb_id or title_id, viewer, when, and for
    a show one of: episode: [season, number] (a rewatch counts again),
    season: n (that season's aired episodes not yet watched), all: true
    (every aired episode not yet watched)}. Returns (title, watches added)."""
    title = _title_for(data)
    who = viewer(data.get('viewer'))
    when = parse_when(data.get('when'))
    now = _now()
    added = []

    def add(season=None, episode=None):
        w = Watch(title=title, viewer=who, season=season, episode=episode,
                  watched_at=when, source='manual', created_at=now)
        db.session.add(w)
        added.append(w)

    if title.tmdb_type == 'movie':
        add()
    else:
        aired = aired_episodes(title)
        if data.get('episode'):
            try:
                s, e = (int(n) for n in data['episode'])
            except (TypeError, ValueError):
                raise WatchError('Which episode?')
            if s < 1 or e < 1:
                raise WatchError('Which episode?')
            add(s, e)
        elif data.get('season') or data.get('all'):
            done = _watched_set(title, who)
            want = int(data['season']) if data.get('season') else None
            for s, e in aired:
                if (want is None or s == want) and (s, e) not in done:
                    add(s, e)
            if not added:
                raise WatchError('Those are all watched already' if aired else
                                 "TMDB doesn't list any aired episodes for that")
        else:
            raise WatchError('Which episode or season?')

    # Watching it again: not stopped any more
    if title.tmdb_type == 'tv' and title.id in stopped_shows():
        found = stopped_shows()
        found.pop(title.id, None)
        _save_setting('stopped_shows', {str(k): v for k, v in found.items()})
    # Watched it: off the watchlist (a show only once it's all caught up)
    entry = WatchlistEntry.query.filter_by(title_id=title.id, viewer=who).first()
    if entry and (title.tmdb_type == 'movie' or not next_episode(title, who)):
        db.session.delete(entry)
    db.session.commit()
    return title, added


def unwatch_episode(title, who, season, episode):
    """Untick an episode: its most recent watch goes."""
    w = (Watch.query.filter_by(title_id=title.id, viewer=who, season=season, episode=episode)
         .order_by(Watch.watched_at.is_(None), Watch.watched_at.desc(), Watch.id.desc()).first())
    if w:
        db.session.delete(w)
        db.session.commit()
    return w is not None


def update_watch(watch, data):
    if 'when' in data:
        watch.watched_at = parse_when(data['when'])
    if 'viewer' in data:
        watch.viewer = viewer(data['viewer'])
    db.session.commit()


def delete_watch(watch):
    db.session.delete(watch)
    db.session.commit()


# ---- Progress ----

def next_episode(title, who, watched=None, refresh=True):
    """The aired episode after the furthest one watched, or None when caught up."""
    aired = aired_episodes(title, refresh)
    watched = _watched_set(title, who) if watched is None else watched
    if not aired:
        return None
    known = set(aired)
    furthest = max((ep for ep in watched if ep in known), default=None)
    if furthest is None:
        return aired[0]
    i = aired.index(furthest)
    return aired[i + 1] if i + 1 < len(aired) else None


def progress(title, who):
    """A show's seasons with how much of each this person has seen."""
    watched = _watched_set(title, who)
    out = []
    for s in seasons(title):
        seen = sum(1 for e in range(1, s.episode_count + 1) if (s.season, e) in watched)
        out.append({'season': s.season, 'name': s.name, 'episodes': s.episode_count, 'seen': seen,
                    'watched': sorted(e for (sn, e) in watched if sn == s.season)})
    nxt = next_episode(title, who, watched)
    total = sum(s['episodes'] for s in out)
    return {'seasons': out, 'next': list(nxt) if nxt else None,
            'seen': sum(s['seen'] for s in out), 'total': total}


def _recent_titles(kind, days, who=None, dated_only=False):
    """{title_id: last watch} for titles watched in the last `days` days. A
    watch with no date counts from when it was logged, unless dated_only
    (catching up on old seasons isn't watching something now)."""
    when = Watch.watched_at if dated_only else db.func.coalesce(Watch.watched_at, Watch.created_at)
    query = (db.session.query(Watch.title_id, db.func.max(when))
             .join(Title, Title.id == Watch.title_id)
             .filter(Title.tmdb_type == kind, when >= _now() - timedelta(days=days)))
    if who is not None:
        query = query.filter(Watch.viewer == who)
    return dict(query.group_by(Watch.title_id).all())


def up_next(who):
    """Shows this person is partway through, most recently watched first."""
    recent = _recent_titles('tv', UP_NEXT_DAYS, who)
    titles = Title.query.filter(Title.id.in_(recent)).options(db.selectinload(Title.tv_seasons)).all() if recent else []
    titles.sort(key=lambda t: recent[t.id], reverse=True)
    stopped = stopped_shows()
    out = []
    budget = 8      # TMDB refreshes per page load; the rest catch up next time
    for t in titles:
        stale = not t.updated_at or t.updated_at < _now() - timedelta(days=SEASONS_STALE_DAYS)
        refresh = budget > 0 and (stale or not t.tv_seasons)
        budget -= refresh
        nxt = next_episode(t, who, refresh=refresh)
        if nxt and not is_stopped(t.id, recent[t.id], stopped):
            out.append((recent[t.id], t, nxt))
    db.session.commit()       # season refreshes
    out.sort(key=lambda r: r[0], reverse=True)
    return [dict(brief(t), next=list(nxt), last=last.isoformat()) for last, t, nxt in out]


def now_watching():
    """Shows anyone's in the middle of: watched in the last month with
    episodes still to see, or caught up within the last 10 days (keeping up
    with a show as it airs). For the public pages: no dates, no names."""
    recent = _recent_titles('tv', NOW_WATCHING_DAYS, dated_only=True)
    if not recent:
        return []
    titles = Title.query.filter(Title.id.in_(recent), Title.hidden == False).all()
    stopped = stopped_shows()
    out = []
    for t in titles:
        if is_stopped(t.id, recent[t.id], stopped):
            continue
        everyone = {(s, e) for s, e in db.session.query(Watch.season, Watch.episode)
                    .filter(Watch.title_id == t.id, Watch.season.isnot(None))}
        nxt = next_episode(t, None, everyone, refresh=False)
        if nxt or recent[t.id] >= _now() - timedelta(days=CAUGHT_UP_DAYS):
            out.append((recent[t.id], t, nxt))
    out.sort(key=lambda r: r[0], reverse=True)
    return [(t, nxt) for _, t, nxt in out]


def shelf_status(title_ids=None):
    """{title_id: 'watched' | 'watching'} for the public shelf. A movie's
    watched once anyone's seen it; a show once every aired episode has been."""
    watching = {t.id for t, _ in now_watching()}
    movie_rows = (db.session.query(Watch.title_id).join(Title, Title.id == Watch.title_id)
                  .filter(Title.tmdb_type == 'movie').distinct())
    out = {tid: 'watched' for (tid,) in movie_rows}
    # Shows: compare distinct episodes seen against the aired count we have
    seen = dict(db.session.query(Watch.title_id, db.func.count(db.distinct(Watch.season * 10000 + Watch.episode)))
                .filter(Watch.season.isnot(None)).group_by(Watch.title_id).all())
    aired = dict(db.session.query(TvSeason.title_id, db.func.sum(TvSeason.episode_count))
                 .group_by(TvSeason.title_id).all())
    for tid, n in seen.items():
        if aired.get(tid) and n >= aired[tid]:
            out[tid] = 'watched'
    for tid in watching:
        out[tid] = 'watching'
    if title_ids is not None:
        out = {k: v for k, v in out.items() if k in title_ids}
    return out


# ---- Watchlist ----

def add_to_watchlist(data):
    title = _title_for(data)
    who = viewer(data.get('viewer'))
    if not WatchlistEntry.query.filter_by(title_id=title.id, viewer=who).first():
        db.session.add(WatchlistEntry(title=title, viewer=who, added_at=_now()))
    db.session.commit()
    return title


def watchlist(who):
    rows = (WatchlistEntry.query.filter_by(viewer=who)
            .order_by(WatchlistEntry.added_at.desc()).all())
    return [dict(brief(r.title), entry_id=r.id, added=r.added_at.isoformat()) for r in rows]


# ---- For the admin page ----

def brief(title):
    return {'id': title.id, 'kind': title.tmdb_type, 'tmdb_id': title.tmdb_id,
            'name': title.name, 'year': title.year,
            'poster': movies.image(title.poster_path, 'w154'),
            'on_shelf': bool(title.copies)}


def watch_dict(w):
    return {'id': w.id, 'title': brief(w.title), 'viewer': w.viewer,
            'season': w.season, 'episode': w.episode, 'source': w.source,
            'watched_at': w.watched_at.isoformat() if w.watched_at else None}


def history(who=None, offset=0, limit=40):
    """Newest first; undated watches after the dated ones."""
    query = Watch.query.options(db.joinedload(Watch.title))
    if who:
        query = query.filter(Watch.viewer == who)
    rows = (query.order_by(Watch.watched_at.is_(None), Watch.watched_at.desc(), Watch.id.desc())
            .offset(max(0, offset)).limit(limit + 1).all())
    return [watch_dict(w) for w in rows[:limit]], len(rows) > limit


def stats(who=None):
    q = db.session.query(Watch).join(Title, Title.id == Watch.title_id)
    if who:
        q = q.filter(Watch.viewer == who)
    return {'movies': q.filter(Title.tmdb_type == 'movie').count(),
            'episodes': q.filter(Title.tmdb_type == 'tv').count()}


def season_episodes(title, season):
    """Episode names for one season, straight from TMDB (not stored)."""
    d = movies.tmdb_get(f'/tv/{title.tmdb_id}/season/{int(season)}') or {}
    aired = {e for s, e in aired_episodes(title, refresh=False) if s == int(season)}
    return [{'episode': e.get('episode_number'), 'name': e.get('name'),
             'air_date': e.get('air_date'), 'aired': e.get('episode_number') in aired}
            for e in d.get('episodes') or [] if e.get('episode_number')]


# ---- The public Watched and Watchlist tabs ----

def _years(title):
    if title.tmdb_type == 'tv' and title.year:
        if title.end_year and title.end_year != title.year:
            return f'{title.year}–{title.end_year}'
        return f'{title.year}–' if not title.end_year else str(title.year)
    return str(title.year) if title.year else None


def _public_card(title):
    formats = sorted({c.item.format for c in title.copies if c.item.format}, key=movies._format_rank)
    return {'id': title.id, 'kind': title.tmdb_type, 'name': title.name,
            'sort': title.sort_name or movies.sort_name(title.name),
            'year': title.year, 'years': _years(title),
            'poster': movies.image(title.poster_path, 'w342'),
            'formats': [movies.FORMAT_SHORT.get(f, f) for f in formats],
            'owned': bool(title.copies),
            'url': f'https://www.themoviedb.org/{title.tmdb_type}/{title.tmdb_id}'}


def public_watched():
    """Everything in the watch log, owned or streamed, for the Watched tab.
    No dates and no names: `recent` is only an order (0 = most recent), and
    watches with no date go last."""
    last = dict(db.session.query(Watch.title_id, db.func.max(Watch.watched_at)).group_by(Watch.title_id).all())
    if not last:
        return []
    plays = dict(db.session.query(Watch.title_id, db.func.count(Watch.id))
                 .filter(Watch.season.is_(None)).group_by(Watch.title_id).all())
    titles = (Title.query.filter(Title.id.in_(last), Title.hidden == False)
              .options(db.selectinload(Title.copies).joinedload(VideoItemTitle.item),
                       db.selectinload(Title.tv_seasons)).all())
    seen_eps = {}
    for tid, s, e in (db.session.query(Watch.title_id, Watch.season, Watch.episode)
                      .filter(Watch.season.isnot(None)).distinct()):
        seen_eps.setdefault(tid, set()).add((s, e))
    watching = {t.id for t, _ in now_watching()}
    order = sorted(titles, key=lambda t: (last[t.id] is None, -(last[t.id].timestamp() if last[t.id] else 0)))
    rank = {t.id: i for i, t in enumerate(order)}
    out = []
    for t in titles:
        card = _public_card(t)
        card['recent'] = rank[t.id]
        card['watching'] = t.id in watching
        if t.tmdb_type == 'movie':
            n = plays.get(t.id, 0)
            card['plays'] = n
            card['progress'] = f'Watched {n}×' if n > 1 else None
        else:
            seen = seen_eps.get(t.id, set())
            card['plays'] = len(seen)
            aired = [(s.season, e) for s in t.tv_seasons for e in range(1, s.episode_count + 1)]
            seasons = len(t.tv_seasons)
            if aired and set(aired) <= seen:
                card['progress'] = None if card['watching'] else 'Seen it all'
            else:
                nxt = next_episode(t, None, seen, refresh=False)
                at = nxt[0] if nxt else max((s for s, _ in seen), default=None)
                card['progress'] = (f'Season {at} of {seasons}' if at and seasons > 1 else
                                    f'{len(seen)} episode{"s" if len(seen) != 1 else ""}')
        out.append(card)
    return out


def public_watchlist():
    """Everything on anyone's watchlist, once each, newest first."""
    rows = (db.session.query(WatchlistEntry.title_id, db.func.max(WatchlistEntry.added_at))
            .group_by(WatchlistEntry.title_id).all())
    if not rows:
        return []
    added = dict(rows)
    titles = Title.query.filter(Title.id.in_(added), Title.hidden == False).options(db.selectinload(Title.copies).joinedload(VideoItemTitle.item)).all()
    order = sorted(titles, key=lambda t: added[t.id], reverse=True)
    rank = {t.id: i for i, t in enumerate(order)}
    return [dict(_public_card(t), recent=rank[t.id]) for t in titles]


# ---- Catching up: marking what's on the shelf that we've already seen ----

def catch_up_candidates(who):
    """Shelf titles this person hasn't logged as watched: movies never
    watched, shows with aired episodes still unseen."""
    titles = (Title.query.filter(Title.hidden == False, Title.copies.any())
              .options(db.selectinload(Title.tv_seasons)).all())
    movies_seen = {tid for (tid,) in db.session.query(Watch.title_id).filter(Watch.viewer == who,
                                                                            Watch.season.is_(None)).distinct()}
    seen_eps = {}
    for tid, s, e in (db.session.query(Watch.title_id, Watch.season, Watch.episode)
                      .filter(Watch.viewer == who, Watch.season.isnot(None)).distinct()):
        seen_eps.setdefault(tid, set()).add((s, e))
    out = []
    for t in titles:
        if t.tmdb_type == 'movie':
            if t.id in movies_seen:
                continue
            some = False
        else:
            aired = {(s.season, e) for s in t.tv_seasons for e in range(1, s.episode_count + 1)}
            seen = seen_eps.get(t.id, set())
            if aired and aired <= seen:
                continue
            some = bool(seen)
        out.append(dict(brief(t), poster=movies.image(t.poster_path, 'w185'), partly=some,
                        sort=t.sort_name or movies.sort_name(t.name)))
    out.sort(key=lambda c: c['sort'])
    return out


def catch_up(who, title_ids):
    """Log each as seen, date unknown: a movie once, a show's every aired
    episode not yet logged. Returns how many titles were marked."""
    done = 0
    for tid in title_ids:
        title = db.session.get(Title, int(tid))
        if not title:
            continue
        try:
            if title.tmdb_type == 'movie':
                if Watch.query.filter_by(title_id=title.id, viewer=who, season=None).first():
                    continue
                log({'title_id': title.id, 'viewer': who, 'when': 'unknown'})
            else:
                log({'title_id': title.id, 'viewer': who, 'when': 'unknown', 'all': True})
            done += 1
        except WatchError:
            db.session.rollback()
    return done



# ---- Shows we've stopped watching ----
# {title_id: when}. A show counts as stopped until someone watches it again.

def stopped_shows():
    found = _setting('stopped_shows')
    return {int(k): v for k, v in found.items()} if isinstance(found, dict) else {}


def is_stopped(title_id, last_watch, stopped=None):
    when = (stopped if stopped is not None else stopped_shows()).get(title_id)
    return bool(when) and (last_watch is None or last_watch.isoformat() <= when)


def set_stopped(title, stopped):
    found = stopped_shows()
    if stopped:
        found[title.id] = _now().isoformat()
    else:
        found.pop(title.id, None)
    _save_setting('stopped_shows', {str(k): v for k, v in found.items()})
    db.session.commit()


# ---- The Watched tab's rows: new episodes, and shows to finish ----

# A season that premiered longer ago than this isn't news any more
NEW_SEASON_DAYS = 365
FINISH_LIMIT = 24


def show_rows():
    """Two lists of (title, next episode) for the Watched tab, after Now
    watching: shows with a season that premiered since anyone last watched
    (they're back!), and shows partway through that nobody's touched in a
    month. Stopped shows are left out of both."""
    when = db.func.coalesce(Watch.watched_at, Watch.created_at)
    last = dict(db.session.query(Watch.title_id, db.func.max(when))
                .join(Title, Title.id == Watch.title_id)
                .filter(Title.tmdb_type == 'tv', Title.hidden == False)
                .group_by(Watch.title_id).all())
    if not last:
        return [], []
    watching = {t.id for t, _ in now_watching()}
    stopped = stopped_shows()
    ids = [tid for tid in last if tid not in watching and not is_stopped(tid, last[tid], stopped)]
    titles = Title.query.filter(Title.id.in_(ids)).options(db.selectinload(Title.tv_seasons)).all() if ids else []
    seen_eps = {}
    for tid, sn, e in (db.session.query(Watch.title_id, Watch.season, Watch.episode)
                       .filter(Watch.title_id.in_(ids), Watch.season.isnot(None)).distinct()):
        seen_eps.setdefault(tid, set()).add((sn, e))
    back, unfinished = [], []
    recent_season = (_now() - timedelta(days=NEW_SEASON_DAYS)).date()
    for t in titles:
        nxt = next_episode(t, None, seen_eps.get(t.id, set()), refresh=False)
        if not nxt:
            continue
        season = next((x for x in t.tv_seasons if x.season == nxt[0]), None)
        premiered = season.air_date if season else None
        if (nxt[1] == 1 and premiered and premiered >= recent_season
                and premiered > last[t.id].date()):
            back.append((premiered, t, nxt))
        else:
            unfinished.append((last[t.id], t, nxt))
    back.sort(key=lambda r: r[0], reverse=True)
    unfinished.sort(key=lambda r: r[0], reverse=True)
    return [(t, n) for _, t, n in back], [(t, n) for _, t, n in unfinished[:FINISH_LIMIT]]


# ---- Keeping running shows' episode lists fresh (for the sync) ----

def refresh_running_shows(limit=40, older_than_hours=20, pause=0.25):
    """Ask TMDB again about shows we've watched that are still running (or
    ended recently), stalest first. Returns how many were refreshed."""
    import time
    cutoff = _now() - timedelta(hours=older_than_hours)
    this_year = _now().year
    watched = db.session.query(Watch.title_id).distinct()
    titles = (Title.query.filter(Title.tmdb_type == 'tv', Title.id.in_(watched),
                                 db.or_(Title.end_year.is_(None), Title.end_year >= this_year - 1),
                                 db.or_(Title.updated_at.is_(None), Title.updated_at < cutoff))
              .order_by(Title.updated_at.is_(None).desc(), Title.updated_at).limit(limit).all())
    done = 0
    for t in titles:
        try:
            movies.refresh_title(t)
            db.session.commit()
            done += 1
        except movies.MovieError:
            db.session.rollback()
            break       # TMDB busy: try again next time
        time.sleep(pause)
    return done
