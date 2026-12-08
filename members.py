"""Band members, from MusicBrainz.

MusicBrainz is the source for who was in a band. It separates real members from
touring and session players ("supporting musician"), and records each stint with
dates, often just years. Undated members still count: thin data is not noise.

  * Matching an artist to MusicBrainz: exact by the Discogs link MusicBrainz
    keeps, else by name when exactly one artist has that exact name. Anything
    else is left for you to pick in admin.
  * A band MusicBrainz doesn't know at all falls back to Discogs' member list.
  * Your Always show / Hide choices live in MemberSetting, which nothing here
    ever changes.

Runs at the end of the nightly sync, within a time budget, oldest first. By hand:
    python members.py              refresh what's due (same as the nightly run)
    python members.py "Trip Shakespeare"   refresh one artist now
    python members.py cleanup      list artists nothing points to any more, offer to delete
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

from models import (db, Artist, Release, Membership, MemberStint, MemberSetting,
                    MusicBrainzLink, ArtistAppearance, ReleaseCredit)

MB_ROOT = 'https://musicbrainz.org/ws/2'
# MusicBrainz asks for a way to reach whoever runs a client. Set MUSICBRAINZ_CONTACT
# (an email or URL) on the server; without it requests are more likely to be throttled.
MB_HEADERS = {
    'User-Agent': 'BasementStacks/1.0' + (f" ( {os.environ['MUSICBRAINZ_CONTACT']} )"
                                          if os.environ.get('MUSICBRAINZ_CONTACT') else ''),
    'Accept': 'application/json',
}
DISCOGS_HEADERS = {
    'Authorization': f"Discogs token={os.environ.get('DISCOGS_TOKEN', '')}",
    'User-Agent': 'BasementStacks/1.0',
}

REFRESH_EVERY = timedelta(days=30)
NOT_FOUND_RETRY = timedelta(days=90)
NIGHTLY_BUDGET = timedelta(minutes=20)


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class MusicBrainzUnavailable(Exception):
    pass


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

_last_mb_call = 0.0


def mb_get(path, **params):
    """GET from MusicBrainz at its 1-request-a-second limit. None on 404.
    It answers 503 "busy" freely; back off and retry before giving up."""
    global _last_mb_call
    params['fmt'] = 'json'
    for attempt in range(6):
        wait = 1.1 - (time.monotonic() - _last_mb_call)
        if wait > 0:
            time.sleep(wait)
        _last_mb_call = time.monotonic()
        try:
            r = requests.get(f'{MB_ROOT}/{path}', params=params, headers=MB_HEADERS, timeout=20)
        except requests.RequestException:
            r = None
        if r is not None and r.status_code == 200:
            return r.json()
        if r is not None and r.status_code == 404:
            return None
        time.sleep(2 * (attempt + 1))
    raise MusicBrainzUnavailable(path)


def discogs_get(path):
    try:
        r = requests.get(f'https://api.discogs.com/{path}', headers=DISCOGS_HEADERS, timeout=20)
    except requests.RequestException:
        return None
    time.sleep(1)
    return r.json() if r.status_code == 200 else None


# ---------------------------------------------------------------------------
# Matching an artist to MusicBrainz
# ---------------------------------------------------------------------------

def _link(artist):
    link = db.session.get(MusicBrainzLink, artist.id)
    if link is None:
        link = MusicBrainzLink(artist_id=artist.id, checked_at=_utcnow(),
                               status='matched' if artist.musicbrainz_id else 'not_found')
        db.session.add(link)
    return link


def match(artist):
    """Find the artist's MusicBrainz id if we can be sure. Returns the link row."""
    link = _link(artist)
    link.checked_at = _utcnow()
    if artist.musicbrainz_id:
        link.status, link.candidates = 'matched', None
        return link

    if artist.discogs_artist_id:
        data = mb_get('url', resource=f'https://www.discogs.com/artist/{artist.discogs_artist_id}',
                      inc='artist-rels')
        ids = {r['artist']['id'] for r in (data or {}).get('relations', []) if r.get('artist')}
        if len(ids) == 1:
            artist.musicbrainz_id = ids.pop()
            link.status, link.candidates = 'matched', None
            return link

    data = mb_get('artist', query=f'artist:"{artist.name}"', limit=5) or {}
    candidates = data.get('artists', [])
    # Only when the name is unambiguous: one artist with exactly this name, a top score
    exact = [c for c in candidates if c['name'].lower() == artist.name.lower()]
    if len(exact) == 1 and exact[0].get('score') == 100:
        artist.musicbrainz_id = exact[0]['id']
        link.status, link.candidates = 'matched', None
    elif candidates:
        link.status = 'needs_pick'
        link.candidates = json.dumps([{
            'id': c['id'], 'name': c['name'], 'disambiguation': c.get('disambiguation', ''),
            'country': c.get('country', ''), 'type': c.get('type', ''), 'score': c.get('score'),
        } for c in candidates])
    else:
        link.status, link.candidates = 'not_found', None
    return link


def pick(artist, mbid):
    """You chose one of the candidates in admin."""
    artist.musicbrainz_id = mbid
    link = _link(artist)
    link.status, link.candidates, link.checked_at = 'matched', None, _utcnow()
    return refresh(artist, rematch=False)


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------

def _year(value):
    try:
        return int(str(value)[:4]) if value else None
    except ValueError:
        return None


def _local_artist(name, mbid=None, discogs_id=None):
    """The Artist row for a member, made if there isn't one."""
    found = None
    if mbid:
        found = Artist.query.filter_by(musicbrainz_id=mbid).first()
    if found is None and discogs_id:
        found = Artist.query.filter_by(discogs_artist_id=str(discogs_id)).first()
    if found is None:
        same_name = Artist.query.filter(db.func.lower(Artist.name) == name.lower()).all()
        # A namesake already tied to someone else in MusicBrainz is someone else
        same_name = [a for a in same_name if not (mbid and a.musicbrainz_id and a.musicbrainz_id != mbid)]
        found = same_name[0] if same_name else None
    if found is None:
        found = Artist(name=name, sort_name=name, hidden=False)
        db.session.add(found)
    if mbid and not found.musicbrainz_id:
        found.musicbrainz_id = mbid
    if discogs_id and not found.discogs_artist_id:
        found.discogs_artist_id = str(discogs_id)
    db.session.flush()
    return found


def _replace_members(group, members):
    """members: {Artist: [(begin_year, end_year), ...]}. Memberships and stints for
    the group become exactly these, plus anyone you set to Always show."""
    keep = {a.id for a in members}
    keep |= {s.artist_id for s in MemberSetting.query.filter_by(group_id=group.id, setting='show')}
    for m in Membership.query.filter_by(group_id=group.id).all():
        if m.artist_id not in keep:
            db.session.delete(m)
    MemberStint.query.filter_by(group_id=group.id).delete()

    for artist, stints in members.items():
        m = Membership.query.filter_by(group_id=group.id, artist_id=artist.id).first()
        if m is None:
            m = Membership(group_id=group.id, artist_id=artist.id)
            db.session.add(m)
        dated = [s for s in stints if s != (None, None)]
        m.is_current = any(end is None for _, end in stints) if stints else True
        begins = [b for b, _ in dated if b]
        ends = [e for _, e in dated if e]
        m.begin_date = datetime(min(begins), 1, 1).date() if begins else None
        m.end_date = datetime(max(ends), 12, 31).date() if ends and not m.is_current else None
        for begin, end in dated:
            db.session.add(MemberStint(group_id=group.id, artist_id=artist.id,
                                       begin_year=begin, end_year=end))


def refresh(artist, rematch=True):
    """Match the artist if need be, then refresh its members. Returns a summary."""
    link = match(artist) if rematch or not artist.musicbrainz_id else _link(artist)
    summary = {'status': link.status, 'source': None, 'members': 0}

    if link.status == 'matched':
        data = mb_get(f'artist/{artist.musicbrainz_id}', inc='artist-rels')
        if data is None:   # merged or deleted in MusicBrainz: match again next time
            artist.musicbrainz_id = None
            link.status = 'not_found'
            summary['status'] = link.status
            db.session.commit()
            return summary
        members = {}
        for rel in data.get('relations', []):
            if rel.get('type') != 'member of band' or rel.get('direction') != 'backward':
                continue
            person = rel['artist']
            local = _local_artist(person['name'], mbid=person['id'])
            stint = (_year(rel.get('begin')), _year(rel.get('end')))
            stints = members.setdefault(local, [])
            if stint not in stints:   # MusicBrainz repeats a stint once per instrument
                stints.append(stint)
        if members or data.get('type') != 'Group':
            _replace_members(artist, members)   # a person has no members: clears Discogs leftovers
            link.members_source = 'musicbrainz'
            summary.update(source='musicbrainz', members=len(members))
            db.session.commit()
            return summary
        # A group MusicBrainz lists no members for: fall through to Discogs

    if artist.discogs_artist_id:
        data = discogs_get(f'artists/{artist.discogs_artist_id}')
        if data is not None:
            members = {}
            for m in data.get('members', []):
                name = _clean(m['name'])
                members[_local_artist(name, discogs_id=m['id'])] = [] if m.get('active', True) else [(None, None)]
            _replace_members(artist, members)
            link.members_source = 'discogs'
            summary.update(source='discogs', members=len(members))
    db.session.commit()
    return summary


def _clean(name):
    import re
    return re.sub(r'\s*\(\d+\)\s*$', '', name or '').strip()


# ---------------------------------------------------------------------------
# Who shows on a band's page
# ---------------------------------------------------------------------------

def shown_in_band(artist_id, group_id):
    """Your setting wins. Otherwise: undated members always count; dated ones count
    if any stint covers the year of a record of the band's you own. Years only, so
    someone who joined in a year you own a record from counts for it."""
    setting = db.session.get(MemberSetting, (group_id, artist_id))
    if setting is not None:
        return setting.setting == 'show'
    stints = [(s.begin_year, s.end_year) for s in
              MemberStint.query.filter_by(group_id=group_id, artist_id=artist_id)]
    if not stints:
        # Not refreshed yet: dates the old MusicBrainz button saved, if any
        m = Membership.query.filter_by(group_id=group_id, artist_id=artist_id).first()
        if m is None or not (m.begin_date or m.end_date):
            return True
        stints = [(m.begin_date.year if m.begin_date else None, m.end_date.year if m.end_date else None)]
    years = {r.release_year for r in Release.query.filter_by(artist_id=group_id, hidden=False)
             if r.release_year}
    return any((begin or 0) <= y <= (end or 9999) for begin, end in stints for y in years)


# ---------------------------------------------------------------------------
# Photos for members who have no records of their own (so the sync never looked)
# ---------------------------------------------------------------------------

def fetch_photo(artist):
    link = _link(artist)
    link.photo_checked_at = _utcnow()
    if not artist.discogs_artist_id and artist.musicbrainz_id:
        data = mb_get(f'artist/{artist.musicbrainz_id}', inc='url-rels') or {}
        for rel in data.get('relations', []):
            url = (rel.get('url') or {}).get('resource', '')
            if rel.get('type') == 'discogs' and '/artist/' in url:
                discogs_id = url.rstrip('/').rsplit('/', 1)[-1].split('-')[0]
                if discogs_id.isdigit() and not Artist.query.filter_by(discogs_artist_id=discogs_id).first():
                    artist.discogs_artist_id = discogs_id
                break
    if artist.discogs_artist_id and not artist.image_url:
        data = discogs_get(f'artists/{artist.discogs_artist_id}') or {}
        images = data.get('images', [])
        primary = next((i for i in images if i.get('type') == 'primary'), images[0] if images else None)
        if primary:
            artist.image_url = primary.get('uri')
    db.session.commit()
    return bool(artist.image_url)


# ---------------------------------------------------------------------------
# The nightly run
# ---------------------------------------------------------------------------

def artists_with_records():
    return (Artist.query.join(Release, Release.artist_id == Artist.id)
            .filter(Release.hidden == False).distinct().all())


def due(artist, now):
    link = artist.mb_link
    if link is None or link.members_source is None and link.status == 'matched':
        return True
    if link.status == 'needs_pick':
        return False           # waiting for you in admin
    if link.status == 'not_found' and link.members_source is None:
        return now - link.checked_at > NOT_FOUND_RETRY
    return now - link.checked_at > REFRESH_EVERY


def run(budget=NIGHTLY_BUDGET, log=print):
    started = _utcnow()
    deadline = started + budget
    todo = [a for a in artists_with_records() if due(a, started)]
    todo.sort(key=lambda a: a.mb_link.checked_at if a.mb_link else datetime.min)
    log(f'Band members: {len(todo)} artists due for a refresh')
    done = 0
    try:
        for artist in todo:
            if _utcnow() > deadline:
                break
            s = refresh(artist)
            done += 1
            if s['status'] == 'needs_pick':
                log(f'  {artist.name}: several MusicBrainz matches, pick one in admin')
            elif s['members'] and s['source']:
                log(f"  {artist.name}: {s['members']} members from {s['source']}")

        # Faces for the members on show, while there's time
        member_ids = {m.artist_id for m in Membership.query.all()}
        no_photo = [a for a in Artist.query.filter(Artist.id.in_(member_ids), Artist.image_url.is_(None)).all()
                    if not (a.mb_link and a.mb_link.photo_checked_at
                            and started - a.mb_link.photo_checked_at < NOT_FOUND_RETRY)]
        photos = 0
        for artist in no_photo:
            if _utcnow() > deadline:
                break
            photos += fetch_photo(artist)
    except MusicBrainzUnavailable:
        db.session.rollback()
        log('  MusicBrainz is too busy right now; the rest waits for tomorrow.')
        return
    left = len(todo) - done
    log(f'Band members: refreshed {done}' + (f', {left} left for tomorrow' if left else '')
        + f'; found {photos} member photos.')


# ---------------------------------------------------------------------------
# One-off tidy: artists that only existed as someone's member
# ---------------------------------------------------------------------------

def orphans(ignore_memberships=()):
    """Artists with nothing pointing at them: no records, credits, appearances,
    memberships or aliases, and nothing you've edited by hand."""
    used = set()
    used |= {r.artist_id for r in Release.query.with_entities(Release.artist_id)}
    live = [m for m in Membership.query if m.id not in ignore_memberships]
    used |= {m.artist_id for m in live} | {m.group_id for m in live}
    used |= {a.artist_id for a in ArtistAppearance.query}
    used |= {a.primary_artist_id for a in Artist.query if a.primary_artist_id} | \
            {a.id for a in Artist.query if a.primary_artist_id}
    used |= {s.artist_id for s in MemberSetting.query} | {s.group_id for s in MemberSetting.query}
    credited = {c.discogs_artist_id for c in ReleaseCredit.query if c.discogs_artist_id}
    return [a for a in Artist.query.order_by(Artist.sort_name)
            if a.id not in used
            and a.discogs_artist_id not in credited
            and not (a.custom_profile or a.display_name or a.birthday)]


def stale_memberships():
    """Old Discogs memberships in bands you don't own records by. The nightly
    refresh only covers bands in the stacks, so nothing would ever clear these."""
    with_records = {r.artist_id for r in Release.query.with_entities(Release.artist_id)}
    linked = {l.artist_id for l in MusicBrainzLink.query if l.members_source}
    shown = {(s.group_id, s.artist_id) for s in MemberSetting.query}
    return [m for m in Membership.query.all()
            if m.group_id not in with_records and m.group_id not in linked
            and (m.group_id, m.artist_id) not in shown]


def cleanup(assume_yes=False):
    stale = stale_memberships()
    stale_ids = {m.id for m in stale}
    gone = orphans(ignore_memberships=stale_ids)
    if not stale and not gone:
        print('Nothing to tidy.')
        return
    if stale:
        print(f'{len(stale)} memberships in bands with no records in the stacks (old Discogs data), e.g.:')
        for m in stale[:15]:
            print(f'  {m.artist.name} in {m.group.name}')
    if gone:
        print(f'{len(gone)} artists with no records, no band to be in and no edits of yours:')
        for a in gone:
            print(f'  #{a.id}  {a.name}')
    if not assume_yes:
        if input(f'Delete these {len(gone)}? [y/N] ').strip().lower() not in ('y', 'yes'):
            print('Left everything in place.')
            return
    for m in stale:
        db.session.delete(m)
    db.session.flush()
    for a in gone:
        MemberStint.query.filter(db.or_(MemberStint.artist_id == a.id, MemberStint.group_id == a.id)).delete()
        link = db.session.get(MusicBrainzLink, a.id)
        if link:
            db.session.delete(link)
        db.session.delete(a)
    db.session.commit()
    print(f'Deleted {len(stale)} memberships and {len(gone)} artists.')


if __name__ == '__main__':
    from app import app
    with app.app_context():
        args = [a for a in sys.argv[1:] if a != '--yes']
        if args[:1] == ['cleanup']:
            cleanup(assume_yes='--yes' in sys.argv)
        elif args:
            artist = Artist.query.filter(db.func.lower(Artist.name) == args[0].lower()).first()
            if artist is None:
                sys.exit(f'No artist called {args[0]!r}')
            print(refresh(artist))
        else:
            run(budget=timedelta(hours=24))
