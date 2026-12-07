import requests
import re
import sys
import os
import time 
import json
import unicodedata
from dotenv import load_dotenv
from datetime import datetime
from app import app, db
from models import Artist, Release, Format, Membership, ArtistAppearance, ReleaseCredit
from discogs_markup import resolve_ids

load_dotenv()

token = os.getenv('DISCOGS_TOKEN')
username = os.getenv('DISCOGS_USERNAME')

headers = {
    'Authorization': f'Discogs token={token}',
    'User-Agent': 'BasementStacks/1.0'
}

def clean_artist_name(name):
    return re.sub(r'\s*\(\d+\)\s*$', '', name).strip()

_discogs_names = {}

def discogs_name(kind, id_):
    """Name/title for a bare Discogs id in profile markup, asked once per sync run."""
    key = (kind, id_)
    if key not in _discogs_names:
        path = {'a': 'artists', 'l': 'labels', 'r': 'releases', 'm': 'masters'}[kind]
        response = requests.get(f'https://api.discogs.com/{path}/{id_}', headers=headers)
        data = response.json() if response.status_code == 200 else {}
        _discogs_names[key] = data.get('name') or data.get('title')
        time.sleep(1)
    return _discogs_names[key]

def normalize_search(text):
    if not text:
        return None
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii').lower()

def sync_artist(artist):
    if not artist.discogs_artist_id:
        return
    
    url = f'https://api.discogs.com/artists/{artist.discogs_artist_id}'
    response = requests.get(url, headers=headers)
    if response.status_code != 200:
        return
    
    data = response.json()
    
    # Profile and URLs
    # Keep Discogs' markup (rendered on the page by discogs_markup.render), but swap
    # bare ids for names now, while we can ask the API
    artist.profile = resolve_ids(data.get('profile') or None, discogs_name)
    artist.urls = json.dumps(data.get('urls', []))
    artist.videos = json.dumps(data.get('videos', []))
    
    # Primary image
    images = data.get('images', [])
    primary = next((img for img in images if img['type'] == 'primary'), None)
    if primary:
        artist.image_url = primary['uri']
    
    # Members (for bands)
    for member in data.get('members', []):
        member_name = clean_artist_name(member['name'])
        member_artist = Artist.query.filter_by(discogs_artist_id=str(member['id'])).first()
        if not member_artist:
            member_artist = Artist(
                name=member_name,
                sort_name=member_name,
                discogs_artist_id=str(member['id'])
            )
            db.session.add(member_artist)
            db.session.flush()
        
        existing = Membership.query.filter_by(
            artist_id=member_artist.id,
            group_id=artist.id
        ).first()
        if not existing:
            membership = Membership(
                artist_id=member_artist.id,
                group_id=artist.id
            )
            db.session.add(membership)
    
    # Groups (for solo artists)
    for group in data.get('groups', []):
        group_name = clean_artist_name(group['name'])
        group_artist = Artist.query.filter_by(discogs_artist_id=str(group['id'])).first()
        if not group_artist:
            group_artist = Artist(
                name=group_name,
                sort_name=group_name,
                discogs_artist_id=str(group['id'])
            )
            db.session.add(group_artist)
            db.session.flush()
        
        existing = Membership.query.filter_by(
            artist_id=artist.id,
            group_id=group_artist.id
        ).first()
        if not existing:
            membership = Membership(
                artist_id=artist.id,
                group_id=group_artist.id
            )
            db.session.add(membership)
    
    db.session.commit()
    time.sleep(1)


# Unattended runs (the nightly sync) remove at most this many on their own.
# More than that is more likely a Discogs hiccup than a sold-off shelf, so it
# waits for a run by hand.
MAX_UNATTENDED_REMOVALS = 25

# What this run saw in the Discogs collection, for pruning what's gone
seen_releases = set()   # Release.id
seen_copies = {}        # (Release.id, format_name) -> [Discogs release ids of copies]


def sync_item(item):
    basic = item['basic_information']
    discogs_id = str(item['id'])
    master_id = str(basic.get('master_id', '')) if basic.get('master_id') else None

    # Fetch master data if available
    cover_image = basic.get('cover_image')
    release_year = basic.get('year')
    tracklist_json = None

    if master_id:
        master_url = f'https://api.discogs.com/masters/{master_id}'
        master_response = requests.get(master_url, headers=headers)
        if master_response.status_code == 200:
            master_data = master_response.json()
            images = master_data.get('images', [])
            primary = next((img for img in images if img['type'] == 'primary'), None)
            if primary:
                cover_image = primary['uri']
            release_year = master_data.get('year', release_year)
            tracklist_json = json.dumps(master_data.get('tracklist', []))
        time.sleep(1)

    individual_tracklist_json = None
    individual_url = f'https://api.discogs.com/releases/{discogs_id}'
    individual_response = requests.get(individual_url, headers=headers)
    if individual_response.status_code == 200:
        individual_data = individual_response.json()
        individual_tracklist_json = json.dumps(individual_data.get('tracklist', []))
    time.sleep(1)

    # Get or create artist
    artist_name = clean_artist_name(basic['artists'][0]['name'])
    artist = Artist.query.filter_by(name=artist_name).first()

    if not artist:
        artist = Artist(
            name=artist_name,
            sort_name=clean_artist_name(basic['artists'][0]['name']),
            discogs_artist_id=str(basic['artists'][0]['id']),
            search_name=normalize_search(artist_name),
            hidden=False
        )
        db.session.add(artist)
        db.session.flush()
    else:
        artist.search_name = normalize_search(artist_name)

    # Find the release this copy belongs to. A release already tied to this exact
    # copy wins, so hand-split releases (two albums sharing a Discogs master) stay
    # put; otherwise group by master, preferring a visible release.
    release = (Release.query.filter_by(discogs_id=discogs_id).order_by(Release.id).first()
               or Release.query.join(Format).filter(Format.discogs_release_id == discogs_id)
                                .order_by(Release.id).first())
    if not release and master_id:
        release = (Release.query.filter_by(master_id=master_id)
                   .order_by(Release.hidden.is_(True), Release.id).first())

    if not release:
        release = Release(
            title=basic['title'],
            artist_id=artist.id,
            release_year=release_year,
            discogs_id=discogs_id,
            master_id=master_id,
            cover_image_url=cover_image,
            genre=basic['genres'][0] if basic.get('genres') else None,
            date_added=datetime.fromisoformat(item['date_added'].replace('Z', '+00:00')),
            tracklist=tracklist_json,
            individual_tracklist=individual_tracklist_json,
            is_customized=False
        )
        db.session.add(release)
        db.session.flush()

    # Normalize and filter formats
    approved_formats = set()
    for fmt in basic.get('formats', []):
        name = fmt['name']
        descriptions = fmt.get('descriptions', [])

        if 'Vinyl' in name:
            if '7"' in descriptions:
                approved_formats.add('7"')
            else:
                approved_formats.add('Vinyl')
        elif name == 'CD':
            approved_formats.add('CD')
        elif name == 'Cassette':
            approved_formats.add('Cassette')
        elif name == 'SACD':
            approved_formats.add('CD')
        # Everything else (Box Set, DVD, All Media, etc.) is ignored

    # Who's credited, when Discogs lists more than one artist. Taken from the
    # copy the release was made from (or any copy, until it has some).
    if discogs_id == release.discogs_id or not release.credits:
        save_credits(release, basic.get('artists', []))

    seen_releases.add(release.id)
    for format_name in approved_formats:
        seen_copies.setdefault((release.id, format_name), []).append(discogs_id)
        existing = Format.query.filter_by(release_id=release.id, format_name=format_name).first()
        if not existing:
            new_format = Format(
                release_id=release.id,
                format_name=format_name,
                discogs_release_id=discogs_id,
                tracklist=individual_tracklist_json
            )
            db.session.add(new_format)
        elif existing.discogs_release_id == discogs_id and individual_tracklist_json:
            # Already fetched this copy above, so keep its tracklist fresh for free
            existing.tracklist = individual_tracklist_json

    db.session.commit()

def save_credits(release, artists):
    wanted = [(clean_artist_name(a['name']), str(a.get('id') or '') or None, (a.get('join') or '').strip() or None)
              for a in artists] if len(artists) > 1 else []
    have = [(c.name, c.discogs_artist_id, c.join_text) for c in release.credits]
    if wanted == have:
        return
    release.credits.clear()
    for i, (name, artist_id, join) in enumerate(wanted):
        release.credits.append(ReleaseCredit(position=i, name=name, discogs_artist_id=artist_id, join_text=join))


def prune_removed(assume_yes=False):
    """Remove what's no longer in the Discogs collection.

    A format goes when no copy in the collection backs it (Anthology 3 loses its
    vinyl but keeps its CD). A release goes when no copy of it is left at all.
    Only call this after the whole collection was fetched.

    Run by hand, it lists them and asks. Run unattended (no terminal, e.g. the
    nightly job), it removes up to MAX_UNATTENDED_REMOVALS and logs them, and
    leaves bigger batches for a run by hand. --yes removes without asking.
    """
    stale_formats = [f for f in Format.query.all()
                     if (f.release_id, f.format_name) not in seen_copies
                     and f.release_id in seen_releases]
    stale_releases = (Release.query
                      .filter(Release.discogs_id.isnot(None))   # only ever prune what a sync made
                      .filter(Release.id.notin_(seen_releases))
                      .order_by(Release.id).all())

    # A format we keep may point at a copy that's gone (you swapped pressings):
    # point it at one you still own, and let its tracklist refetch
    for f in Format.query.filter(Format.release_id.in_(seen_releases)).all():
        copies = seen_copies.get((f.release_id, f.format_name))
        if copies and f.discogs_release_id not in copies:
            f.discogs_release_id = copies[0]
            f.tracklist = None
    db.session.commit()

    if not stale_formats and not stale_releases:
        print('Nothing to remove: the database matches your Discogs collection.')
        return

    print()
    print('No longer in your Discogs collection:')
    for r in stale_releases:
        print(f'  #{r.id}  {r.artist.name} – {r.title}  (whole release)')
    for f in stale_formats:
        r = f.release
        print(f'  #{r.id}  {r.artist.name} – {r.title}  ({f.format_name} copy only)')
    total = len(stale_releases) + len(stale_formats)
    if assume_yes:
        pass
    elif sys.stdin.isatty():
        answer = input(f'Remove these {total}? [y/N] ')
        if answer.strip().lower() not in ('y', 'yes'):
            print('Left everything in place.')
            return
    elif total > MAX_UNATTENDED_REMOVALS:
        print(f'WARNING: {total} to remove is more than an unattended run will do on its own '
              f'({MAX_UNATTENDED_REMOVALS}). Left everything in place: run `python sync.py` by hand '
              f'to review the list, or `python sync.py --yes` to remove them all.')
        return

    for f in stale_formats:
        db.session.delete(f)
    for r in stale_releases:
        ArtistAppearance.query.filter_by(release_id=r.id).delete()
        Format.query.filter_by(release_id=r.id).delete()
        db.session.delete(r)
    db.session.commit()
    print(f'Removed {len(stale_releases)} releases and {len(stale_formats)} format copies.')


def sync_collection(assume_yes=False):
    page = 1
    total_pages = 1
    expected = synced = 0
    complete = True

    while page <= total_pages:
        url = f'https://api.discogs.com/users/{username}/collection/folders/0/releases?page={page}&per_page=100'
        response = requests.get(url, headers=headers)
        if response.status_code != 200:
            print(f'Discogs returned {response.status_code} on page {page}; stopping here.')
            complete = False
            break
        data = response.json()

        total_pages = data['pagination']['pages']
        expected = data['pagination']['items']
        print(f"Syncing page {page} of {total_pages}...")

        for item in data['releases']:
            sync_item(item)
            synced += 1

        page += 1

    # Pruning on a partial (or empty: wrong username?) download would delete
    # records you still own
    if complete and synced and synced == expected:
        prune_removed(assume_yes)
    else:
        print(f'Only got {synced} of {expected} items from Discogs, so nothing was removed this run.')

    print("Syncing artist data...")
    artists = Artist.query.join(Release).filter(
        Artist.discogs_artist_id.isnot(None)
    ).distinct().all()
    for i, artist in enumerate(artists):
        print(f"Syncing artist {i+1} of {len(artists)}: {artist.name}")
        sync_artist(artist)

    print("Sync complete!")

if __name__ == '__main__':
    with app.app_context():
        sync_collection(assume_yes='--yes' in sys.argv)