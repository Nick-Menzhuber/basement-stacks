"""Video games: look them up on IGDB, turn case barcodes into games, and keep
the Arcade's shelf of copies.

Like the record shelf, a game we have on two platforms shows twice (Mario Kart
on SNES and on N64), and two copies on the same platform show once. Box art is
served from IGDB's image CDN, which they provide for this, so nothing is stored.

IGDB signs in through Twitch: the server trades TWITCH_CLIENT_ID and
TWITCH_CLIENT_SECRET for an access token and renews it when it runs out.
"""
import os
import re
import time
from datetime import datetime, timezone

import requests

from models import db, VideoGame, VideoGameCopy, GameGroup, GameGroupMember

IGDB = 'https://api.igdb.com/v4'
TOKEN_URL = 'https://id.twitch.tv/oauth2/token'
IMAGES = 'https://images.igdb.com/igdb/image/upload'
TIMEOUT = 12

# The platforms the admin offers, in the order it lists them. media decides the
# icon: a few consoles get their own cartridge, other carts share one, discs
# use the CD. Ids are IGDB's.
PLATFORMS = [
    # Nintendo
    {'id': 18, 'name': 'NES', 'full': 'Nintendo Entertainment System', 'media': 'cart', 'icon': 'NES'},
    {'id': 19, 'name': 'SNES', 'full': 'Super Nintendo', 'media': 'cart', 'icon': 'SNES'},
    {'id': 4, 'name': 'N64', 'full': 'Nintendo 64', 'media': 'cart', 'icon': 'N64'},
    {'id': 21, 'name': 'GameCube', 'full': 'Nintendo GameCube', 'media': 'disc'},
    {'id': 5, 'name': 'Wii', 'full': 'Wii', 'media': 'disc'},
    {'id': 41, 'name': 'Wii U', 'full': 'Wii U', 'media': 'disc'},
    {'id': 130, 'name': 'Switch', 'full': 'Nintendo Switch', 'media': 'cart'},
    {'id': 508, 'name': 'Switch 2', 'full': 'Nintendo Switch 2', 'media': 'cart'},
    {'id': 33, 'name': 'Game Boy', 'full': 'Game Boy', 'media': 'cart'},
    {'id': 22, 'name': 'Game Boy Color', 'full': 'Game Boy Color', 'media': 'cart'},
    {'id': 24, 'name': 'Game Boy Advance', 'full': 'Game Boy Advance', 'media': 'cart'},
    {'id': 20, 'name': 'DS', 'full': 'Nintendo DS', 'media': 'cart'},
    {'id': 37, 'name': '3DS', 'full': 'Nintendo 3DS', 'media': 'cart'},
    # Sony
    {'id': 7, 'name': 'PlayStation', 'full': 'PlayStation', 'media': 'disc'},
    {'id': 8, 'name': 'PS2', 'full': 'PlayStation 2', 'media': 'disc'},
    {'id': 9, 'name': 'PS3', 'full': 'PlayStation 3', 'media': 'disc'},
    {'id': 48, 'name': 'PS4', 'full': 'PlayStation 4', 'media': 'disc'},
    {'id': 167, 'name': 'PS5', 'full': 'PlayStation 5', 'media': 'disc'},
    {'id': 38, 'name': 'PSP', 'full': 'PlayStation Portable', 'media': 'disc'},
    {'id': 46, 'name': 'Vita', 'full': 'PlayStation Vita', 'media': 'cart'},
    # Microsoft
    {'id': 11, 'name': 'Xbox', 'full': 'Xbox', 'media': 'disc'},
    {'id': 12, 'name': 'Xbox 360', 'full': 'Xbox 360', 'media': 'disc'},
    {'id': 49, 'name': 'Xbox One', 'full': 'Xbox One', 'media': 'disc'},
    {'id': 169, 'name': 'Xbox Series', 'full': 'Xbox Series X|S', 'media': 'disc'},
    # Sega
    {'id': 64, 'name': 'Master System', 'full': 'Sega Master System', 'media': 'cart'},
    {'id': 29, 'name': 'Genesis', 'full': 'Sega Genesis', 'media': 'cart'},
    {'id': 35, 'name': 'Game Gear', 'full': 'Sega Game Gear', 'media': 'cart'},
    {'id': 78, 'name': 'Sega CD', 'full': 'Sega CD', 'media': 'disc'},
    {'id': 32, 'name': 'Saturn', 'full': 'Sega Saturn', 'media': 'disc'},
    {'id': 23, 'name': 'Dreamcast', 'full': 'Dreamcast', 'media': 'disc'},
    # Everything else
    {'id': 59, 'name': 'Atari 2600', 'full': 'Atari 2600', 'media': 'cart'},
    {'id': 86, 'name': 'TurboGrafx-16', 'full': 'TurboGrafx-16', 'media': 'cart'},
    {'id': 6, 'name': 'PC', 'full': 'PC', 'media': 'digital'},
    {'id': 14, 'name': 'Mac', 'full': 'Mac', 'media': 'digital'},
]
PLATFORM = {p['id']: p for p in PLATFORMS}

# Main games, bundles, standalone expansions, remakes, remasters, expanded
# games and ports: not mods, DLC, episodes, updates or fan forks
GAME_TYPES = '(0,3,4,8,9,10,11)'


class GameError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def cover(image_id, size='cover_big'):
    """Box art. Sizes: cover_small (90x128), cover_big (264x374), 720p, 1080p."""
    return f'{IMAGES}/t_{size}/{image_id}.jpg' if image_id else None


def icon(platform_id, digital=False):
    """The format icon, like the vinyl/CD/cassette ones on the record shelf."""
    if digital:
        return '/static/icons/Digital.png'
    p = PLATFORM.get(platform_id, {})
    if p.get('icon'):
        return f"/static/icons/{p['icon']}.png"
    return {'cart': '/static/icons/Cartridge.png', 'disc': '/static/icons/CD.png'}.get(
        p.get('media'), '/static/icons/Digital.png')


def platform_name(platform_id):
    return PLATFORM.get(platform_id, {}).get('name', 'Other')


# ---- IGDB ----

_token = {'value': None, 'expires': 0}


def _access_token():
    # IGDB_ACCESS_TOKEN skips the trade: for testing with a token made by hand
    if os.environ.get('IGDB_ACCESS_TOKEN'):
        return os.environ['IGDB_ACCESS_TOKEN']
    if _token['value'] and time.time() < _token['expires'] - 300:
        return _token['value']
    client_id, secret = os.environ.get('TWITCH_CLIENT_ID'), os.environ.get('TWITCH_CLIENT_SECRET')
    if not client_id or not secret:
        raise GameError('TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET are not set on the server')
    try:
        r = requests.post(TOKEN_URL, timeout=TIMEOUT, data={
            'client_id': client_id, 'client_secret': secret, 'grant_type': 'client_credentials'})
    except requests.RequestException:
        raise GameError("Couldn't reach Twitch to sign in to IGDB. Try again in a moment?")
    if not r.ok:
        raise GameError('Twitch turned down the IGDB sign-in. Check TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET.')
    body = r.json()
    _token['value'] = body['access_token']
    _token['expires'] = time.time() + int(body.get('expires_in') or 3600)
    return _token['value']


def igdb(endpoint, query, _retry=True):
    client_id = os.environ.get('TWITCH_CLIENT_ID')
    if not client_id:
        raise GameError('TWITCH_CLIENT_ID is not set on the server')
    token = _access_token()
    try:
        r = requests.post(f'{IGDB}/{endpoint}', data=query.encode('utf-8'), timeout=TIMEOUT,
                          headers={'Client-ID': client_id, 'Authorization': f'Bearer {token}',
                                   'Accept': 'application/json'})
    except requests.RequestException:
        raise GameError("Couldn't reach IGDB. Try again in a moment?")
    if r.status_code == 401 and _retry and not os.environ.get('IGDB_ACCESS_TOKEN'):
        _token['value'] = None        # expired early: get a new one, once
        return igdb(endpoint, query, _retry=False)
    if r.status_code == 429:
        raise GameError('IGDB says slow down. Try again in a few seconds.')
    if not r.ok:
        raise GameError(f'IGDB had a problem ({r.status_code}). Try again?')
    return r.json()


def _quote(text):
    return '"' + re.sub(r'["\\]', ' ', text or '').strip()[:150] + '"'


def _year(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).year if timestamp else None


def sort_name(name):
    import movies
    return movies.sort_name(name)


def _simple(text):
    return re.sub(r'[^a-z0-9]+', ' ', (text or '').lower()).strip()


# Special editions and bundles sort after the game itself, unless asked for
EDITION = re.compile(r'\b(edition|bundle|collection|pack|deluxe|goty)\b', re.I)


def search(query, platform_id=None):
    """Title search -> results for the admin page, best first. With a platform,
    only games IGDB has on it."""
    query = (query or '').strip()
    if not query:
        return []
    where = f'game_type = {GAME_TYPES}'
    if platform_id:
        where += f' & platforms = ({int(platform_id)})'
    rows = igdb('games', f'search {_quote(query)}; '
                         'fields name,first_release_date,platforms,cover.image_id,total_rating_count,game_type; '
                         f'where {where}; limit 30;')
    want = _simple(query)
    # IGDB's search ranks re-releases and odd editions high: an exact name first,
    # then the ones people have actually played
    rows.sort(key=lambda g: (_simple(g.get('name')) != want,
                             bool(EDITION.search(g.get('name') or '')) and not EDITION.search(query),
                             not _simple(g.get('name')).startswith(want),
                             -(g.get('total_rating_count') or 0)))
    return [_result(g) for g in rows[:15]]


def _result(g):
    platforms = [p for p in (g.get('platforms') or []) if p in PLATFORM]
    platforms.sort(key=lambda p: PLATFORMS.index(PLATFORM[p]))
    return {
        'igdb_id': g['id'],
        'name': g.get('name'),
        'year': _year(g.get('first_release_date')),
        'cover': cover((g.get('cover') or {}).get('image_id'), 'cover_small'),
        'platforms': [{'id': p, 'name': platform_name(p)} for p in platforms],
    }


def fetch_details(igdb_id):
    rows = igdb('games', 'fields name,slug,summary,first_release_date,cover.image_id,genres.name,'
                         'involved_companies.company.name,involved_companies.developer,'
                         'involved_companies.publisher,franchises.name,collections.name,'
                         'multiplayer_modes.offlinemax,game_modes.name,platforms; '
                         f'where id = {int(igdb_id)};')
    if not rows:
        raise GameError("IGDB doesn't have that game any more")
    g = rows[0]
    companies = g.get('involved_companies') or []
    def names(flag):
        return ', '.join(dict.fromkeys(c['company']['name'] for c in companies
                                       if c.get(flag) and c.get('company')))[:300] or None
    franchise = next((f['name'] for f in (g.get('franchises') or []) + (g.get('collections') or [])), None)
    offline = [m.get('offlinemax') for m in g.get('multiplayer_modes') or [] if m.get('offlinemax')]
    solo_only = [m['name'] for m in g.get('game_modes') or []] == ['Single player']
    return {
        'igdb_id': g['id'], 'slug': g.get('slug'), 'name': g.get('name'),
        'year': _year(g.get('first_release_date')),
        'summary': g.get('summary'),
        'cover_image_id': (g.get('cover') or {}).get('image_id'),
        'genres': ', '.join(x['name'] for x in g.get('genres') or [])[:300] or None,
        'developer': names('developer'), 'publisher': names('publisher'),
        'franchise': franchise,
        'max_players': max(offline) if offline else (1 if solo_only else None),
        'platforms': [p for p in (g.get('platforms') or []) if p in PLATFORM],
    }


def get_or_create_game(igdb_id):
    try:
        igdb_id = int(igdb_id)
    except (TypeError, ValueError):
        raise GameError('Unknown game')
    game = VideoGame.query.filter_by(igdb_id=igdb_id).first()
    if game is None:
        game = VideoGame(igdb_id=igdb_id, date_added=_now())
        _apply(game, fetch_details(igdb_id))
        db.session.add(game)
    return game


def refresh_game(game):
    _apply(game, fetch_details(game.igdb_id))
    db.session.commit()


def _apply(game, d):
    for field in ('slug', 'name', 'year', 'summary', 'cover_image_id', 'genres', 'developer',
                  'publisher', 'franchise', 'max_players'):
        setattr(game, field, d.get(field))
    game.name = (game.name or '')[:300]
    game.sort_name = sort_name(game.name)
    game.updated_at = _now()


# ---- Barcodes ----

# What a store listing says about the platform, most specific first
PLATFORM_PATTERNS = [
    (r'switch\s*2', 508), (r'switch', 130),
    (r'ps5|playstation\s*5', 167), (r'ps4|playstation\s*4', 48), (r'ps3|playstation\s*3', 9),
    (r'ps2|playstation\s*2', 8), (r'\bpsp\b|playstation\s*portable', 38), (r'\bvita\b', 46),
    (r'\bps1\b|\bpsx\b|playstation(?!\s*\d)', 7),
    (r'xbox\s*series', 169), (r'xbox\s*one', 49), (r'xbox\s*360', 12), (r'\bxbox\b', 11),
    (r'wii\s*u', 41), (r'\bwii\b', 5), (r'gamecube|\bngc\b', 21),
    (r'\b3ds\b', 37), (r'nintendo\s*ds\b|\bnds\b', 20),
    (r'game\s*boy\s*advance|\bgba\b', 24), (r'game\s*boy\s*colou?r|\bgbc\b', 22), (r'game\s*boy', 33),
    (r'nintendo\s*64|\bn64\b', 4), (r'super\s*nintendo|\bsnes\b', 19), (r'\bnes\b', 18),
    (r'genesis|mega\s*drive', 29), (r'dreamcast', 23), (r'saturn', 32),
    (r'\bpc\b|windows', 6),
]
NOISE = re.compile(
    r"\b((standard|launch|day\s*one|deluxe|digital\s*deluxe|collector'?s|limited|special|"
    r"physical|game\s*of\s*the\s*year|goty|anniversary|greatest\s*hits|player'?s\s*choice|"
    r"platinum\s*hits|nintendo\s*selects)\s+edition|greatest\s*hits|player'?s\s*choice|"
    r"platinum\s*hits|nintendo\s*selects|nintendo|sony|microsoft|sega|video\s*game|game\s*disc|"
    r"region\s*free|ntsc|pal|brand\s*new|new|sealed|complete|cib|(game|cartridge|cart|disc)\s*only|"
    r"cartridge|cart|disc|case|only)\b", re.I)


def read_listing(product):
    """'Super Mario Odyssey - Nintendo Switch Standard Edition' -> the platform
    it's for and a title to search."""
    text = product or ''
    platform = next((pid for pattern, pid in PLATFORM_PATTERNS if re.search(pattern, text, re.I)), None)
    title = re.sub(r'\[[^\]]*\]|\([^)]*\)', ' ', text)
    for pattern, _ in PLATFORM_PATTERNS:
        title = re.sub(pattern, ' ', title, flags=re.I)
    title = NOISE.sub(' ', title)
    title = re.sub(r'\s+[-–|,]\s*$|^\s*[-–|,]\s+', ' ', title)
    title = re.sub(r'\s*[-–|]\s*(?=[-–|]|$)', ' ', title)
    title = re.sub(r'\s+', ' ', title).strip(' -–|:,')
    return {'platform_id': platform, 'query': title}


def known_upc(upc):
    return VideoGameCopy.query.filter_by(upc=upc).order_by(VideoGameCopy.id).all() if upc else []


def scan(upc):
    """Everything the admin page needs after a barcode scan."""
    import movies
    out = {'upc': upc, 'known': [copy_dict(c) for c in known_upc(upc)],
           'product': None, 'read': None, 'results': [], 'error': None}
    if out['known']:
        return out
    try:
        out['product'] = movies.lookup_upc(upc)
    except movies.MovieError as e:
        out['error'] = str(e)
        return out
    if not out['product']:
        out['error'] = "The barcode database doesn't know that one. Search by title instead."
        return out
    read = read_listing(out['product'])
    out['read'] = read
    if read['query']:
        out['results'] = search(read['query'], read['platform_id'])
        if not out['results'] and ':' in read['query']:
            read['query'] = read['query'].split(':')[0].strip()
            out['results'] = search(read['query'], read['platform_id'])
        if not out['results'] and read['platform_id']:
            out['results'] = search(read['query'])
    return out


# ---- Copies ----

def _platform(value):
    try:
        platform_id = int(value)
    except (TypeError, ValueError):
        raise GameError('Pick the platform')
    if platform_id not in PLATFORM:
        raise GameError('Pick one of the listed platforms')
    return platform_id


def _copy_fields(copy, data, upc):
    copy.upc = upc or None
    copy.location = (data.get('location') or '').strip()[:200] or None
    copy.notes = (data.get('notes') or '').strip() or None


def _upc(data):
    import movies
    upc = data.get('upc')
    if upc:
        upc = movies.normalize_upc(upc)
        if not upc:
            raise GameError("That barcode doesn't check out")
    return upc


def save_copy(data, copy=None):
    """Edit one copy: {igdb_id, platform_id, digital, upc, location, notes}."""
    platform_id = _platform(data.get('platform_id'))
    upc = _upc(data)
    game = get_or_create_game(data.get('igdb_id'))
    if copy is None:
        copy = VideoGameCopy(date_added=_now())
        db.session.add(copy)
    copy.game = game
    copy.platform_id = platform_id
    copy.digital = bool(data.get('digital'))
    _copy_fields(copy, data, upc)
    db.session.commit()
    return copy


def add_copies(data):
    """A new game on one or more platforms at once:
    {igdb_id, platforms: [{platform_id, digital}], upc, location, notes}.
    The barcode goes on the first physical copy: a case has one."""
    wanted = data.get('platforms')
    if wanted is None and data.get('platform_id'):
        wanted = [{'platform_id': data['platform_id'], 'digital': data.get('digital')}]
    seen, platforms = set(), []
    for w in wanted or []:
        key = (_platform(w.get('platform_id')), bool(w.get('digital')))
        if key not in seen:
            seen.add(key)
            platforms.append(key)
    if not platforms:
        raise GameError('Tick at least one platform')
    upc = _upc(data)
    game = get_or_create_game(data.get('igdb_id'))
    copies = []
    barcode_used = False
    for platform_id, digital in platforms:
        copy = VideoGameCopy(date_added=_now(), game=game, platform_id=platform_id, digital=digital)
        _copy_fields(copy, data, None if (digital or barcode_used) else upc)
        barcode_used = barcode_used or bool(copy.upc)
        db.session.add(copy)
        copies.append(copy)
    db.session.commit()
    return copies


def delete_copy(copy):
    """The game stays in the catalog; the shelf and the TV only show games we
    have a copy of."""
    db.session.delete(copy)
    db.session.commit()


def game_dict(game):
    return {
        'id': game.id, 'igdb_id': game.igdb_id, 'name': game.name, 'year': game.year,
        'cover': cover(game.cover_image_id, 'cover_small'), 'hidden': game.hidden,
        'developer': game.developer,
    }


def copy_dict(copy):
    others = [c for c in copy.game.copies if c.id != copy.id]
    return {
        'id': copy.id, 'platform_id': copy.platform_id, 'platform': platform_name(copy.platform_id),
        'digital': copy.digital, 'upc': copy.upc, 'location': copy.location, 'notes': copy.notes,
        'icon': icon(copy.platform_id, copy.digital),
        'game': game_dict(copy.game),
        'others': [{'id': c.id, 'platform': platform_name(c.platform_id), 'digital': c.digital} for c in others],
        'added': copy.date_added.isoformat() if copy.date_added else None,
    }


def copies_of(igdb_id):
    game = VideoGame.query.filter_by(igdb_id=int(igdb_id)).first()
    return [copy_dict(c) for c in game.copies] if game else []


# ---- The shelf ----

UNGROUPED = 100000


class GameOrder:
    """Where each game shelves in A–Z. A game in a group shelves under the
    group's name, at its place in the group; the rest under their own names."""

    def __init__(self):
        self.place = {}
        for m in GameGroupMember.query.options(db.joinedload(GameGroupMember.group)).all():
            self.place[m.game_id] = (sort_name(m.group.name), m.position)

    def key(self, game):
        if game.id in self.place:
            return self.place[game.id]
        return (game.sort_name or sort_name(game.name), UNGROUPED + (game.year or 0))


def _platform_rank(platform_id):
    return PLATFORMS.index(PLATFORM[platform_id]) if platform_id in PLATFORM else len(PLATFORMS)


def shelf_cards(games, order=None):
    """One card per game, with every platform we have it on: like an album on
    vinyl and CD. Each kind of icon shows once."""
    order = order or GameOrder()
    cards = []
    for game in games:
        copies = sorted(game.copies, key=lambda c: (_platform_rank(c.platform_id), c.digital))
        platforms = list(dict.fromkeys(platform_name(c.platform_id) for c in copies))
        icons = {}
        for c in copies:
            src = icon(c.platform_id, c.digital)
            label = 'Digital' if c.digital else platform_name(c.platform_id)
            icons.setdefault(src, [])
            if label not in icons[src]:
                icons[src].append(label)
        sort_key, rank = order.key(game)
        added = max((c.date_added for c in copies), default=game.date_added)
        cards.append({
            'id': game.id, 'name': game.name, 'sort': sort_key, 'rank': rank,
            'year': game.year, 'cover': cover(game.cover_image_id, 'cover_big'),
            'platforms': platforms,
            'icons': [{'src': src, 'title': ', '.join(labels)} for src, labels in icons.items()],
            'digital': any(c.digital for c in copies),
            'developer': game.developer, 'genres': game.genres, 'franchise': game.franchise,
            'players': players_text(game.max_players),
            'added': added.isoformat() if added else None,
            'url': f'https://www.igdb.com/games/{game.slug}' if game.slug else None,
        })
    return cards


# ---- Groups (admin) ----

def _brief(game):
    return {'id': game.id, 'name': game.name, 'year': game.year,
            'cover': cover(game.cover_image_id, 'cover_small'), 'franchise': game.franchise,
            'group_id': game.group_member.group_id if game.group_member else None}


def groups_state():
    """The groups, and IGDB series we have two or more of that aren't grouped yet."""
    games = (VideoGame.query.filter(VideoGame.copies.any())
             .options(db.selectinload(VideoGame.group_member)).all())
    groups = []
    for g in GameGroup.query.options(db.selectinload(GameGroup.members)).order_by(GameGroup.name).all():
        groups.append({'id': g.id, 'name': g.name,
                       'games': [_brief(m.game) for m in g.members]})
    groups.sort(key=lambda g: sort_name(g['name']))
    series = {}
    for game in games:
        if game.franchise and not game.group_member:
            series.setdefault(game.franchise, []).append(game)
    suggestions = [{'name': name, 'games': [_brief(x) for x in sorted(found, key=lambda x: (x.year or 9999, x.sort_name or ''))]}
                   for name, found in series.items() if len(found) >= 2]
    suggestions.sort(key=lambda s: (-len(s['games']), sort_name(s['name'])))
    return {'groups': groups, 'suggestions': suggestions,
            'games': sorted((_brief(x) for x in games), key=lambda b: sort_name(b['name']))}


def save_group(data, group=None):
    """{name, order: [game ids]} -> the group. A game already in another group moves here."""
    name = (data.get('name') or '').strip()[:200]
    if not name:
        raise GameError('Give the group a name')
    try:
        order = list(dict.fromkeys(int(x) for x in data.get('order') or []))
    except (TypeError, ValueError):
        raise GameError('Unknown game')
    order = [i for i in order if db.session.get(VideoGame, i)]
    if len(order) < 2:
        raise GameError('A group needs at least two games')
    if group is None:
        group = GameGroup(name=name, created_at=_now())
        db.session.add(group)
        db.session.flush()
    group.name = name
    GameGroupMember.query.filter(db.or_(GameGroupMember.group_id == group.id,
                                        GameGroupMember.game_id.in_(order))).delete(synchronize_session='fetch')
    for position, game_id in enumerate(order):
        db.session.add(GameGroupMember(group_id=group.id, game_id=game_id, position=position))
    db.session.commit()
    # Groups left with fewer than two games aren't groups any more
    for g in GameGroup.query.all():
        if GameGroupMember.query.filter_by(group_id=g.id).count() < 2:
            GameGroupMember.query.filter_by(group_id=g.id).delete()
            db.session.delete(g)
    db.session.commit()
    return group


def delete_group(group):
    GameGroupMember.query.filter_by(group_id=group.id).delete()
    db.session.delete(group)
    db.session.commit()


def players_text(n):
    if not n:
        return None
    return 'Solo' if n == 1 else f'1–{n} players'


def game_payload(game):
    """A game for the bar TV, shaped like a release so the screensaver can show it."""
    platforms = []
    for c in sorted(game.copies, key=lambda c: PLATFORMS.index(PLATFORM[c.platform_id]) if c.platform_id in PLATFORM else 99):
        name = platform_name(c.platform_id)
        if name not in platforms:
            platforms.append(name)
    meta = [str(game.year) if game.year else None,
            (game.genres or '').split(', ')[0] or None, players_text(game.max_players)]
    return {
        'kind': 'videogame',
        'id': game.id,
        'title': game.name,
        # The publisher reads better than IGDB's studio names ("Nintendo", not
        # "Nintendo Entertainment Analysis & Development")
        'artist': (game.publisher or game.developer or '').split(', ')[0],
        'release_year': None,
        'meta': ' · '.join(m for m in meta if m),
        'cover_image_url': cover(game.cover_image_id, '1080p'),
        'chips': platforms,
        'formats': [],
        'tracklist': [],
    }
