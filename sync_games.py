"""Sync owned board and card games from BoardGameGeek into the games table.

Run it like sync.py, from the project folder with .env loaded:

    python sync_games.py

Needs in .env:
    BGG_USERNAME   your BoardGameGeek username
    BGG_TOKEN      the token from boardgamegeek.com/applications

Upserts by BGG id, so a game keeps its internal id across syncs. Fields you set
by hand (custom_image_url, hidden) are never overwritten.
"""
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

load_dotenv()

API = 'https://boardgamegeek.com/xmlapi2'
USERNAME = os.getenv('BGG_USERNAME')
TOKEN = os.getenv('BGG_TOKEN')
THING_BATCH = 20        # BGG's current limit on ids per /thing request
PAUSE_SECONDS = 2       # be polite: BGG rate-limits hard

session = requests.Session()
session.headers['User-Agent'] = 'BasementStacks/1.0'
if TOKEN:
    session.headers['Authorization'] = f'Bearer {TOKEN}'


def _int(value):
    try:
        n = int(value)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def get_xml(url, params):
    """GET with BGG's quirks: 202 means 'queued, ask again', 429 means slow down."""
    for attempt in range(10):
        r = session.get(url, params=params, timeout=60)
        if r.status_code == 200:
            return ET.fromstring(r.content)
        if r.status_code in (202, 429, 500, 503):
            wait = 5 * (attempt + 1)
            print(f'  BGG says {r.status_code}, waiting {wait}s...')
            time.sleep(wait)
            continue
        if r.status_code == 401:
            raise SystemExit('BGG refused the request (401). Check BGG_TOKEN in .env.')
        r.raise_for_status()
    raise SystemExit('BGG kept the request queued too long. Try again in a few minutes.')


def parse_collection(root):
    """Collection XML -> {bgg_id: fields}.

    Owning two copies lists a game twice, sometimes with less data on one, so
    duplicates merge: the first copy to have a value for a field wins.
    """
    games = {}
    for item in root.findall('item'):
        bgg_id = item.get('objectid')
        stats = item.find('stats')
        stats = stats.attrib if stats is not None else {}
        fields = {
            'bgg_id': bgg_id,
            'name': (item.findtext('name') or '').strip(),
            'publisher': None,   # filled from /thing; None clears a stale value
            'year_published': _int(item.findtext('yearpublished')),
            'image_url': (item.findtext('image') or '').strip() or None,
            'min_players': _int(stats.get('minplayers')),
            'max_players': _int(stats.get('maxplayers')),
            'min_playtime': _int(stats.get('minplaytime')),
            'max_playtime': _int(stats.get('maxplaytime') or stats.get('playingtime')),
        }
        if bgg_id in games:
            for key, value in fields.items():
                if not games[bgg_id].get(key):
                    games[bgg_id][key] = value
        else:
            games[bgg_id] = fields
    return games


# BGG's placeholder publishers, as they should read on the TV (None: leave it off)
PUBLISHER_NAMES = {
    '(Public Domain)': 'Public domain',
    '(Self-Published)': 'Self-published',
    '(Web published)': 'Web published',
    '(Unknown)': None,
}


def parse_publishers(root):
    """Thing XML -> {bgg_id: first listed publisher}."""
    publishers = {}
    for item in root.findall('item'):
        link = item.find("link[@type='boardgamepublisher']")
        if link is not None:
            name = PUBLISHER_NAMES.get(link.get('value'), link.get('value'))
            if name:
                publishers[item.get('id')] = name
    return publishers


def fetch_collection():
    print(f'Fetching the games {USERNAME} owns on BoardGameGeek...')
    root = get_xml(f'{API}/collection', {
        'username': USERNAME,
        'own': 1,
        'stats': 1,
        'excludesubtype': 'boardgameexpansion',
    })
    games = parse_collection(root)
    print(f'Found {len(games)} games.')

    ids = list(games)
    for start in range(0, len(ids), THING_BATCH):
        batch = ids[start:start + THING_BATCH]
        print(f'Fetching publishers {start + 1}-{start + len(batch)} of {len(ids)}...')
        time.sleep(PAUSE_SECONDS)
        for bgg_id, publisher in parse_publishers(
                get_xml(f'{API}/thing', {'id': ','.join(batch)})).items():
            if bgg_id in games:
                games[bgg_id]['publisher'] = publisher
    return games


def upsert(games):
    from models import db, Game

    added = updated = 0
    for fields in games.values():
        game = Game.query.filter_by(bgg_id=fields['bgg_id']).first()
        if game is None:
            game = Game(bgg_id=fields['bgg_id'], hidden=False,
                        date_added=datetime.now(timezone.utc).replace(tzinfo=None))
            db.session.add(game)
            added += 1
        else:
            updated += 1
        for key, value in fields.items():
            setattr(game, key, value)
    db.session.commit()

    # Report, don't delete: a game missing from BGG may just be lent out
    gone = Game.query.filter(Game.bgg_id.notin_(list(games))).all() if games else []
    print(f'Sync complete: {added} added, {updated} updated.')
    if gone:
        print('No longer marked as owned on BGG (left as-is; hide them in the DB if they are gone):')
        for g in gone:
            print(f'  #{g.id} {g.name}')


if __name__ == '__main__':
    if not USERNAME:
        raise SystemExit('Set BGG_USERNAME in .env')
    if not TOKEN:
        raise SystemExit('Set BGG_TOKEN in .env (create one at boardgamegeek.com/applications)')
    from app import app
    with app.app_context():
        upsert(fetch_collection())
