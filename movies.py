"""Movies and TV: look up titles on TMDB, turn disc barcodes into titles, and
keep the shelf of physical items.

The shelf is titles, not boxes. A VideoItem is the physical thing (one disc, or
a box set) and holds one or more Titles; a Title can be on several items. So the
Indiana Jones set shows as four films, and Raiders shows "4K · DVD" if it's in
two items.

TMDB images are served from TMDB's own image CDN, which they provide for exactly
this, so nothing is downloaded or stored.
"""
import os
import re
import unicodedata
from datetime import datetime, timezone

import requests

from models import (db, Title, VideoItem, VideoItemTitle, ShelfGroup, ShelfGroupCollection,
                    ShelfGroupTitle, TvSeason, TitlePoster)

TMDB = 'https://api.themoviedb.org/3'
IMAGES = 'https://image.tmdb.org/t/p'
UPCITEMDB = 'https://api.upcitemdb.com/prod/trial/lookup'
TIMEOUT = 12
REGION = 'US'

FORMATS = ['4K Ultra HD', 'Blu-ray', 'DVD', 'VHS', 'Digital', 'Other']
FORMAT_SHORT = {'4K Ultra HD': '4K', 'Blu-ray': 'Blu-ray', 'DVD': 'DVD', 'VHS': 'VHS', 'Digital': 'Digital',
                'Other': 'Other'}

# Where a digital copy lives. Most are on Movies Anywhere, so that one shows as
# plain "Digital"; the rest show the store's name in its place.
STORES = ['Movies Anywhere', 'Apple TV', 'Prime Video', 'YouTube', 'Fandango at Home', 'Google TV',
          'Plex', 'Other']
DEFAULT_STORE = 'Movies Anywhere'
STORE_SHORT = {'Movies Anywhere': 'Digital', 'Apple TV': 'Apple', 'Prime Video': 'Prime',
               'YouTube': 'YouTube', 'Fandango at Home': 'Fandango', 'Google TV': 'Google',
               'Plex': 'Plex', 'Other': 'Digital'}
# Reading a store out of the old free-text "where it lives", for digital items
STORE_PATTERNS = [
    (r'movies\s*anywhere|\bma\b', 'Movies Anywhere'),
    (r'apple|itunes', 'Apple TV'),
    (r'prime|amazon', 'Prime Video'),
    (r'youtube', 'YouTube'),
    (r'fandango|vudu', 'Fandango at Home'),
    (r'google', 'Google TV'),
    (r'plex', 'Plex'),
]


class MovieError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def image(path, size='w342', title_id=None):
    """A TMDB image URL; or for a poster we supplied ('local:<version>'), ours."""
    if path and path.startswith('local:'):
        if not title_id:
            return None
        small = size in ('w92', 'w154', 'w185')
        return f"/movies/{title_id}/{'thumb' if small else 'poster'}.jpg?v={path[6:]}"
    return f'{IMAGES}/{size}{path}' if path else None


def poster(title, size='w342'):
    return image(title.poster_path, size, title.id)


def is_homemade(title):
    """Titles TMDB doesn't have get a negative id, so they never clash with one."""
    return (title.tmdb_id or 0) < 0


def title_url(title):
    return None if is_homemade(title) else f'https://www.themoviedb.org/{title.tmdb_type}/{title.tmdb_id}'


# ---- TMDB ----

def tmdb_get(path, **params):
    token = os.environ.get('TMDB_TOKEN')
    if not token:
        raise MovieError('TMDB_TOKEN is not set on the server')
    try:
        r = requests.get(f'{TMDB}{path}', params=params or None, timeout=TIMEOUT,
                         headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'})
    except requests.RequestException:
        raise MovieError("Couldn't reach TMDB. Try again in a moment?")
    if r.status_code == 404:
        return None
    if r.status_code == 429:
        raise MovieError('TMDB says slow down. Try again in a few seconds.')
    if not r.ok:
        raise MovieError(f'TMDB had a problem ({r.status_code}). Try again?')
    return r.json()


def _year(date_text):
    m = re.match(r'(\d{4})', date_text or '')
    return int(m.group(1)) if m else None


def _result(r, media_type=None):
    """A TMDB search result -> the small dict the admin page shows."""
    kind = media_type or r.get('media_type')
    return {
        'tmdb_type': kind,
        'tmdb_id': r['id'],
        'name': r.get('title') or r.get('name'),
        'year': _year(r.get('release_date') or r.get('first_air_date')),
        'poster': image(r.get('poster_path'), 'w154'),
        'overview': (r.get('overview') or '')[:300],
    }


def search(query, kind=None):
    """Movies and TV shows matching a title. kind narrows it to 'movie' or 'tv'."""
    query = (query or '').strip()
    if not query:
        return []
    year = None
    m = re.search(r'\((\d{4})\)\s*$|\s(\d{4})$', query)   # "Dune (1984)" or "Dune 1984"
    if m:
        year = int(m.group(1) or m.group(2))
        query = query[:m.start()].strip() or query
    homemade = _search_homemade(query, kind)
    # "The Muppet Show Season 1 (DVD)": search for the show, not the box
    read = read_product_title(query)
    if read['query'] and read['query'].lower() != query.lower():
        query = read['query']
    if kind == 'movie':
        params = {'query': query, 'include_adult': 'false'}
        if year:
            params['year'] = year
        data = tmdb_get('/search/movie', **params) or {}
        return homemade + [_result(r, 'movie') for r in data.get('results', [])[:12]]
    if kind == 'tv':
        params = {'query': query, 'include_adult': 'false'}
        if year:
            params['first_air_date_year'] = year
        data = tmdb_get('/search/tv', **params) or {}
        return homemade + [_result(r, 'tv') for r in data.get('results', [])[:12]]
    data = tmdb_get('/search/multi', query=query, include_adult='false') or {}
    results = [_result(r) for r in data.get('results', []) if r.get('media_type') in ('movie', 'tv')]
    if year:   # put the year's match first, without losing the rest
        results.sort(key=lambda r: r['year'] != year)
    return homemade + results[:12]


def _search_homemade(query, kind=None):
    """Our own titles (not on TMDB) whose name matches, so they can go on items."""
    from flask import has_app_context
    if not has_app_context() or not query.strip():
        return []
    q = Title.query.filter(Title.tmdb_id < 0, Title.name.ilike(f'%{query.strip()}%'))
    if kind in ('movie', 'tv'):
        q = q.filter(Title.tmdb_type == kind)
    return [dict(_brief_result(t), homemade=True) for t in q.order_by(Title.name).limit(5)]


def _brief_result(t):
    return {'tmdb_type': t.tmdb_type, 'tmdb_id': t.tmdb_id, 'name': t.name, 'year': t.year,
            'poster': poster(t, 'w154'), 'overview': (t.overview or '')[:300]}


# ---- Homemade titles: ones TMDB doesn't have ----

def save_homemade(data, title=None, poster_upload=None):
    """Create or edit a title by hand: {kind, name, year, people, runtime, overview, genres}."""
    name = (data.get('name') or '').strip()[:300]
    if not name:
        raise MovieError('Give it a title')
    kind = data.get('kind') if data.get('kind') in ('movie', 'tv') else 'movie'

    def num(key, lo, hi):
        v = str(data.get(key) or '').strip()
        if not v:
            return None
        if not v.isdigit() or not lo <= int(v) <= hi:
            raise MovieError(f"That {key} doesn't look right")
        return int(v)

    if title is None:
        lowest = db.session.query(db.func.min(Title.tmdb_id)).scalar() or 0
        title = Title(tmdb_type=kind, tmdb_id=min(lowest, 0) - 1, date_added=_now())
        db.session.add(title)
    elif not is_homemade(title):
        raise MovieError('Only homemade titles can be edited by hand')
    title.tmdb_type = kind if not title.copies else title.tmdb_type
    title.name = name
    title.sort_name = sort_name(name)
    title.year = num('year', 1880, 2100)
    title.runtime = num('runtime', 1, 2000) if kind == 'movie' else None
    title.season_count = (num('seasons', 1, 100) or 1) if title.tmdb_type == 'tv' else None
    title.people = (data.get('people') or '').strip()[:300] or None
    title.genres = (data.get('genres') or '').strip()[:300] or None
    title.overview = (data.get('overview') or '').strip()[:4000] or None
    title.updated_at = _now()
    db.session.flush()
    if poster_upload is not None:
        import books
        try:
            big, small = books.process_cover(poster_upload)
        except books.BookError as e:
            raise MovieError(str(e))
        existing = db.session.get(TitlePoster, title.id)
        if existing:
            existing.image, existing.thumb = big, small
        else:
            db.session.add(TitlePoster(title_id=title.id, image=big, thumb=small))
        title.poster_path = f'local:{int(_now().timestamp())}'
    elif data.get('remove_poster'):
        TitlePoster.query.filter_by(title_id=title.id).delete()
        title.poster_path = None
    db.session.commit()
    return title


def homemade_dict(title):
    return dict(_brief_result(title), id=title.id, people=title.people, runtime=title.runtime,
                genres=title.genres, overview=title.overview, seasons=title.season_count, homemade=True)


def search_collections(query):
    data = tmdb_get('/search/collection', query=query) or {}
    return [{'id': c['id'], 'name': c['name'], 'poster': image(c.get('poster_path'), 'w154')}
            for c in data.get('results', [])[:5]]


def collection(collection_id):
    """The films in a TMDB collection, oldest first."""
    data = tmdb_get(f'/collection/{collection_id}')
    if not data:
        return None
    parts = sorted(data.get('parts') or [], key=lambda p: p.get('release_date') or '9999')
    return {'id': data['id'], 'name': data['name'],
            'parts': [_result(p, 'movie') for p in parts if p.get('release_date')]}


def _us_movie_certification(release_dates):
    for country in (release_dates or {}).get('results', []):
        if country.get('iso_3166_1') == REGION:
            for rd in country.get('release_dates', []):
                if rd.get('certification'):
                    return rd['certification']
    return None


def _us_tv_rating(content_ratings):
    for r in (content_ratings or {}).get('results', []):
        if r.get('iso_3166_1') == REGION and r.get('rating'):
            return r['rating']
    return None


def sort_name(name):
    s = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode('ascii').lower()
    s = re.sub(r'^(the|a|an)\s+', '', s.strip())
    return re.sub(r'[^a-z0-9 ]+', '', s)[:300]


def fetch_details(kind, tmdb_id):
    """Full details for a title, as Title column values."""
    if kind == 'movie':
        d = tmdb_get(f'/movie/{tmdb_id}', append_to_response='credits,release_dates')
        if not d:
            raise MovieError('TMDB has no movie with that ID')
        coll = d.get('belongs_to_collection') or {}
        directors = [c['name'] for c in (d.get('credits') or {}).get('crew', []) if c.get('job') == 'Director']
        return {
            'name': d.get('title'), 'year': _year(d.get('release_date')), 'end_year': None,
            'overview': d.get('overview') or None,
            'poster_path': d.get('poster_path'), 'backdrop_path': d.get('backdrop_path'),
            'runtime': d.get('runtime') or None, 'season_count': None,
            'genres': ', '.join(g['name'] for g in d.get('genres') or [])[:300] or None,
            'people': ', '.join(directors)[:300] or None,
            'certification': _us_movie_certification(d.get('release_dates')),
            'collection_id': coll.get('id'), 'collection_name': coll.get('name'),
        }
    if kind == 'tv':
        d = tmdb_get(f'/tv/{tmdb_id}', append_to_response='content_ratings')
        if not d:
            raise MovieError('TMDB has no TV show with that ID')
        ended = d.get('status') in ('Ended', 'Canceled')
        return {
            '_seasons': aired_seasons(d),
            'name': d.get('name'), 'year': _year(d.get('first_air_date')),
            'end_year': _year(d.get('last_air_date')) if ended else None,
            'overview': d.get('overview') or None,
            'poster_path': d.get('poster_path'), 'backdrop_path': d.get('backdrop_path'),
            'runtime': None, 'season_count': d.get('number_of_seasons') or None,
            'genres': ', '.join(g['name'] for g in d.get('genres') or [])[:300] or None,
            'people': ', '.join(c['name'] for c in d.get('created_by') or [])[:300] or None,
            'certification': _us_tv_rating(d.get('content_ratings')),
            'collection_id': None, 'collection_name': None,
        }
    raise MovieError('Unknown title type')


def get_or_create_title(kind, tmdb_id):
    """The Title for a TMDB movie or show, fetching it from TMDB the first time."""
    tmdb_id = int(tmdb_id)
    title = Title.query.filter_by(tmdb_type=kind, tmdb_id=tmdb_id).first()
    if title:
        return title
    if tmdb_id < 0:
        raise MovieError("That homemade title isn't here any more")
    details = fetch_details(kind, tmdb_id)
    seasons = details.pop('_seasons', None)
    title = Title(tmdb_type=kind, tmdb_id=tmdb_id, date_added=_now(), updated_at=_now(), **details)
    title.sort_name = sort_name(title.name)
    db.session.add(title)
    db.session.flush()
    if seasons is not None:
        _store_seasons(title, seasons)
    return title


def refresh_title(title):
    if is_homemade(title):
        return      # nothing on TMDB to refresh from
    details = fetch_details(title.tmdb_type, title.tmdb_id)
    seasons = details.pop('_seasons', None)
    for key, value in details.items():
        setattr(title, key, value)
    title.sort_name = sort_name(title.name)
    title.updated_at = _now()
    if seasons is not None:
        _store_seasons(title, seasons)


def aired_seasons(d):
    """A show's seasons from TMDB's details, counting only episodes that have
    aired (TMDB counts announced ones too). Specials (season 0) are left out."""
    last = d.get('last_episode_to_air') or {}
    last_season, last_episode = last.get('season_number') or 0, last.get('episode_number') or 0
    out = []
    for s in d.get('seasons') or []:
        n = s.get('season_number')
        if not n or n > last_season:
            continue
        count = s.get('episode_count') or 0
        if n == last_season:
            count = min(count, last_episode) if count else last_episode
        if count:
            out.append({'season': n, 'name': (s.get('name') or '')[:200] or None,
                        'episode_count': count, 'air_date': _date(s.get('air_date'))})
    return out


def _date(text):
    try:
        return datetime.strptime(text or '', '%Y-%m-%d').date()
    except ValueError:
        return None


def _store_seasons(title, seasons):
    title.tv_seasons = [TvSeason(season=s['season'], name=s['name'], episode_count=s['episode_count'],
                                 air_date=s['air_date']) for s in seasons]


# ---- Barcodes ----

def normalize_upc(text):
    """Scanned or typed barcode -> 12-digit UPC-A or 13-digit EAN, or None."""
    digits = re.sub(r'\D', '', text or '')
    if len(digits) == 13 and digits.startswith('0'):
        digits = digits[1:]      # EAN-13 form of a UPC-A
    if len(digits) not in (12, 13):
        return None
    body, check = digits[:-1], int(digits[-1])
    weights = (3, 1) if len(digits) == 12 else (1, 3)
    total = sum(int(c) * weights[i % 2] for i, c in enumerate(body))
    return digits if (10 - total % 10) % 10 == check else None


# What a product listing says about the disc, as (pattern, format), most specific first
FORMAT_PATTERNS = [
    (r'4k|ultra\s*hd|\buhd\b', '4K Ultra HD'),
    (r'blu-?\s*ray|\bbd\b', 'Blu-ray'),
    (r'\bdvd\b', 'DVD'),
    (r'\bvhs\b', 'VHS'),
]

# Marketing words that aren't part of the title
NOISE = [
    r'\[[^\]]*\]', r'\((?:[^)]*(?:blu|dvd|4k|uhd|digital|widescreen|full ?screen|edition|region|'
    r'combo|disc|copy|steelbook|pack|anniversary|remaster|import|bilingual|sous-titr)[^)]*)\)',
    r'4k\s*ultra\s*hd', r'ultra\s*hd', r'\buhd\b', r'\b4k\b', r'blu-?\s*ray', r'\bdvd\b', r'\bvhs\b',
    r'\+\s*digital(\s*(code|copy|hd))?', r'\bdigital\s*(code|copy|hd)\b', r'\bdigital\b',
    r'\b(widescreen|full\s*screen|fullscreen)\b', r'\b(special|collector\'?s|limited|deluxe|ultimate|'
    r'extended|theatrical|director\'?s\s*cut|anniversary|remastered|definitive)(\s+edition)?\b',
    r'\bedition\b', r'\bsteelbook\b', r'\bcombo\s*pack\b', r'\b\d+\s*-?\s*discs?\b', r'\bdisc\b',
    r'\bregion\s*\w+\b', r'\bimport\b', r'\bwith\s+bonus\b.*$', r'\bbilingual\b',
]

BUNDLE_WORDS = re.compile(r'\b(collection|complete|trilogy|quadrilogy|saga|box\s*set|anthology|'
                          r'double\s+feature|triple\s+feature|\d+\s*-?\s*(film|movie)s?|adventures|'
                          r'seasons?|series)\b', re.I)


WORD_NUMBERS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
                'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12}
BUNDLE_TAIL = (r'collection|adventures|trilogy|quadrilogy|saga|box\s*set|anthology|'
               r'complete\s+series|series|seasons?')


def read_product_title(product):
    """'Indiana Jones: The Complete Adventures [Blu-ray] + Digital' ->
    {'query': 'Indiana Jones', 'format': 'Blu-ray', 'bundle': True, 'season': None}"""
    text = product or ''
    fmt = next((f for pattern, f in FORMAT_PATTERNS if re.search(pattern, text, re.I)), None)
    bundle = bool(BUNDLE_WORDS.search(text))
    seasons = read_seasons(text)
    season = seasons[0] if seasons else None
    q = text
    # "4-Movie Collection" is a count, not part of the title
    q = re.sub(r'\b(\d+|two|three|four|five|six|seven|eight)\s*-?\s*(film|movie)s?\b(\s+(collection|set|pack))?',
               ' ', q, flags=re.I)
    q = re.sub(r'\b\d+(st|nd|rd|th)\s+anniversary\b', ' ', q, flags=re.I)
    for pattern in NOISE:
        q = re.sub(pattern, ' ', q, flags=re.I)
    # "Franchise: The Something Trilogy" -> the franchise
    m = re.match(r'(.+?)\s*(?::|\s[-–]\s)\s*(.+)$', q)
    if m and (bundle or season) and re.search(r'\b(' + BUNDLE_TAIL + r')\b', m.group(2), re.I):
        q = m.group(1)
    q = re.sub(r'\b(the\s+)?complete\s+(series|seasons?.*|collection)\b.*$', ' ', q, flags=re.I)
    q = re.sub(r'\b(seasons?|series)\s+' + _NUM + r'\b.*$', ' ', q, flags=re.I)
    q = re.sub(r'\bs\d{1,2}\b.*$', ' ', q, flags=re.I)
    q = re.sub(r'\b(collection|trilogy|quadrilogy|anthology|saga|box\s*set)\b', ' ', q, flags=re.I)
    q = re.sub(r'[\[\]()+/|,]', ' ', q)
    q = re.sub(r'\s+', ' ', q).strip(' -–:;.')
    return {'query': q, 'format': fmt, 'bundle': bundle, 'season': season, 'seasons': seasons}


_NUM = r'(?:\d{1,2}|' + '|'.join(WORD_NUMBERS) + r')'


def _num(word):
    word = word.lower()
    return int(word) if word.isdigit() else WORD_NUMBERS[word]


def read_seasons(text):
    """'Season 1' -> [1]; 'Seasons 1 and 2', 'Season One & Two', 'Seasons 1-3' -> [1, 2(, 3)];
    'S2' -> [2]. [] when it names none."""
    text = text or ''
    m = re.search(r'\b(?:seasons?|series)\s+(' + _NUM + r')\s*(?:-|–|to|thru|through)\s*(' + _NUM + r')\b', text, re.I)
    if m:
        a, b = _num(m.group(1)), _num(m.group(2))
        if 0 < a <= b <= a + 30:
            return list(range(a, b + 1))
    m = re.search(r'\b(?:seasons?|series)\s+(' + _NUM + r'(?:\s*(?:,|&|and|\+)\s*' + _NUM + r')*)\b', text, re.I)
    if m:
        return sorted({_num(w) for w in re.findall(_NUM, m.group(1), re.I) if _num(w) > 0})
    m = re.search(r'\bs(\d{1,2})\b', text, re.I)
    return [int(m.group(1))] if m else []


def lookup_upc(upc):
    """A barcode -> the product name a UPC database has for it, or None.
    Raises MovieError when the database can't be asked (e.g. over its daily limit)."""
    try:
        r = requests.get(UPCITEMDB, params={'upc': upc}, timeout=TIMEOUT,
                         headers={'Accept': 'application/json'})
    except requests.RequestException:
        raise MovieError("Couldn't reach the barcode database")
    if r.status_code == 429:
        raise MovieError("The barcode database's free daily limit is used up. Search by title instead.")
    if r.status_code in (400, 404):
        return None
    if not r.ok:
        raise MovieError(f'The barcode database had a problem ({r.status_code})')
    items = (r.json() or {}).get('items') or []
    return items[0].get('title') if items else None


def known_upc(upc):
    """Items already in the catalog with this barcode."""
    return VideoItem.query.filter_by(upc=upc).order_by(VideoItem.id).all() if upc else []


def scan(upc):
    """Everything the admin page needs after a barcode scan."""
    out = {'upc': upc, 'known': [item_dict(i) for i in known_upc(upc)],
           'product': None, 'read': None, 'results': [], 'collections': [], 'error': None}
    if out['known']:
        return out
    try:
        out['product'] = lookup_upc(upc)
    except MovieError as e:
        out['error'] = str(e)
        return out
    if not out['product']:
        out['error'] = "The barcode database doesn't know that one. Search by title instead."
        return out
    read = read_product_title(out['product'])
    out['read'] = read
    # What to call the item: the listing, minus the store's format and bonus bits
    name = re.sub(r'\[[^\]]*\]|\((?:[^)]*(?:blu|dvd|4k|uhd|digital|combo|widescreen)[^)]*)\)|\+\s*digital.*$',
                  ' ', out['product'], flags=re.I)
    out['name'] = re.sub(r'\s+', ' ', name).strip(' -–:+') or out['product']
    if read['query']:
        kind = 'tv' if read['season'] else None
        out['results'] = search(read['query'], kind)
        if not out['results'] and ':' in read['query']:   # "Twin Peaks: From Z to A"
            read['query'] = read['query'].split(':')[0].strip()
            out['results'] = search(read['query'], kind)
        if read['bundle'] and not read['season']:
            out['collections'] = search_collections(read['query'])
    return out


# ---- Items ----

def _runs(nums, sep='–'):
    """[1, 2, 3, 5] -> '1–3, 5'."""
    nums = sorted(nums)
    if not nums:
        return ''
    runs, start, prev = [], nums[0], nums[0]
    for n in nums[1:] + [None]:
        if n is not None and n == prev + 1:
            prev = n
            continue
        runs.append(f'{start}{sep}{prev}' if prev > start else str(start))
        if n is not None:
            start = prev = n
    return ', '.join(runs)


def _number_set(text, limit=500):
    """'1-4+12-13' or '1-3, 5' -> {1, 2, 3, 4, 12, 13}."""
    nums = set()
    for part in re.split(r'[,+\s]+', str(text or '')):
        m = re.fullmatch(r'(\d+)\s*[-–]\s*(\d+)', part)
        if m:
            lo, hi = sorted((int(m.group(1)), int(m.group(2))))
            nums.update(range(lo, min(hi, lo + limit) + 1))
        elif part.isdigit():
            nums.add(int(part))
    nums.discard(0)
    return nums


def holdings(seasons):
    """What an item has of a show, from its stored seasons:
    '1,2,4:1-13' -> {1: None, 2: None, 4: {1, ..., 13}}. None means the whole
    season; an empty dict means the whole show."""
    out = {}
    for token in (seasons or '').split(','):
        token = token.strip()
        if not token:
            continue
        if ':' in token:
            n, eps = token.split(':', 1)
            n, eps = n.strip(), _number_set(eps)
            if not n.isdigit() or not eps or (int(n) in out and out[int(n)] is None):
                continue      # a whole season beats part of it
            out[int(n)] = (out.get(int(n)) or set()) | eps
        else:
            for n in _number_set(token, 60):
                out[n] = None
    return out


def _store_holdings(held):
    """The reverse of holdings(): {1: None, 4: {1..13}} -> '1,4:1-13'."""
    parts = []
    for n in sorted(held):
        eps = held[n]
        parts.append(str(n) if eps is None else f"{n}:{_runs(eps, '-').replace(', ', '+')}")
    return ','.join(parts) or None


def parse_seasons(value):
    """From the admin form: [1, 2, {'season': 4, 'episodes': [1, 2, 3]}], or text
    like '1-3, 5' or '1,4:1-13'. -> '1,2,3,5' / '1,4:1-13'; None is the whole show."""
    held = {}
    if isinstance(value, list):
        for v in value:
            if isinstance(v, dict):
                n = v.get('season')
                eps = {int(e) for e in (v.get('episodes') or []) if str(e).strip().isdigit() and int(e) > 0}
                if str(n).strip().isdigit() and int(n) > 0 and eps and held.get(int(n), set()) is not None:
                    held[int(n)] = held.get(int(n), set()) | eps
            elif str(v).strip().isdigit() and int(v) > 0:
                held[int(v)] = None
    else:
        held = holdings(str(value or '').replace(' ', ''))
    return _store_holdings(held)


def seasons_text(seasons):
    """'1,2,3,5' -> 'Seasons 1–3, 5'; '1:1-13' -> 'Season 1, episodes 1–13'; None -> None."""
    held = holdings(seasons)
    if not held:
        return None
    whole = [n for n, eps in held.items() if eps is None]
    parts = []
    if whole:
        parts.append(('Season ' if len(whole) == 1 else 'Seasons ') + _runs(whole))
    for n in sorted(k for k, eps in held.items() if eps is not None):
        eps = held[n]
        parts.append(f"Season {n}, episode{'s' if len(eps) > 1 else ''} {_runs(eps).replace(', ', ' + ')}")
    return '; '.join(parts)


def season_parts(seasons):
    """For the admin form: [1, 2, {'season': 4, 'episodes': [1, ..., 13]}]."""
    return [n if eps is None else {'season': n, 'episodes': sorted(eps)}
            for n, eps in sorted(holdings(seasons).items())]


def owned_text(title):
    """What we have of a show, merged across every item it's on:
    'Complete series', 'Seasons 1–3', 'Season 1 · 13 of 42 episodes',
    'Seasons 1–3, parts of 4–7'. None for a film or nothing held."""
    if title.tmdb_type != 'tv' or not title.copies:
        return None
    if any(not c.seasons for c in title.copies):
        return 'Complete series' if title.end_year else 'All seasons'
    merged = {}
    for c in title.copies:
        for n, eps in holdings(c.seasons).items():
            if eps is None or merged.get(n, set()) is None:
                merged[n] = None
            else:
                merged[n] = merged.get(n, set()) | eps
    counts = {s.season: s.episode_count for s in title.tv_seasons}
    for n, eps in list(merged.items()):
        if eps is not None and counts.get(n) and eps >= set(range(1, counts[n] + 1)):
            merged[n] = None      # every set put together makes the whole season
    whole = sorted(n for n, eps in merged.items() if eps is None)
    partial = sorted(n for n, eps in merged.items() if eps is not None)
    if title.season_count and not partial and set(whole) >= set(range(1, title.season_count + 1)):
        return 'Complete series' if title.end_year else 'All seasons'
    text = (('Season ' if len(whole) == 1 else 'Seasons ') + _runs(whole)) if whole else ''
    if len(partial) == 1:
        n = partial[0]
        have = len(merged[n])
        of = f' of {counts[n]}' if counts.get(n) else ''
        bit = f"{have}{of} episode{'s' if have > 1 or of else ''}"
        text = f'{text}, Season {n} · {bit}' if text else f'Season {n} · {bit}'
    elif partial:
        text = f'{text}, parts of {_runs(partial)}' if text else f'Parts of Seasons {_runs(partial)}'
    return text or None


def episodes(tmdb_id, season):
    """A season's episodes from TMDB, for picking which ones a set has."""
    d = tmdb_get(f'/tv/{int(tmdb_id)}/season/{int(season)}')
    if not d:
        raise MovieError("TMDB doesn't list that season")
    return [{'n': e.get('episode_number'), 'name': e.get('name') or f"Episode {e.get('episode_number')}",
             'air_date': e.get('air_date')} for e in d.get('episodes') or [] if e.get('episode_number')]


def save_item(data, item=None):
    """Create or update an item and what's on it, from the admin form's JSON:
    {name, format, upc, location, notes, contents: [{tmdb_type, tmdb_id, seasons}]}"""
    name = (data.get('name') or '').strip()[:300]
    contents = data.get('contents') or []
    if not contents:
        raise MovieError("Add at least one movie or show that's on it")
    upc = data.get('upc')
    if upc:
        upc = normalize_upc(upc)
        if not upc:
            raise MovieError("That barcode doesn't check out")
    fmts = clean_formats(data.get('formats') if 'formats' in data else data.get('format'))
    store = None
    if 'Digital' in fmts:
        store = data.get('store') or DEFAULT_STORE
        if store not in STORES:
            store = 'Other'

    titles = []
    for c in contents:
        kind = c.get('tmdb_type')
        if kind not in ('movie', 'tv'):
            raise MovieError('Unknown title type')
        title = get_or_create_title(kind, c.get('tmdb_id'))
        seasons = parse_seasons(c.get('seasons')) if kind == 'tv' else None
        if seasons and ':' in seasons and not title.tv_seasons:
            try:      # episode counts, to tell when the sets add up to a whole season
                refresh_title(title)
            except MovieError:
                pass
        titles.append((title, seasons))

    if fmts == ['Digital']:
        upc = None      # a purchase in an app, not a box
    if item is None:
        item = VideoItem(date_added=_now())
        db.session.add(item)
    item.name = name or (titles[0][0].name if len(titles) == 1 else ' / '.join(t.name for t, _ in titles))[:300]
    item.format = ','.join(fmts) or None
    item.store = store
    item.upc = upc or None
    item.location = (data.get('location') or '').strip()[:200] or None
    item.notes = (data.get('notes') or '').strip() or None
    item.contents = [VideoItemTitle(title=t, seasons=s, position=i) for i, (t, s) in enumerate(titles)]
    db.session.commit()
    return item


def delete_item(item):
    """Titles stay in the catalog (the watchlist will want them); the shelf and
    the TV only show titles that are on some item."""
    db.session.delete(item)
    db.session.commit()


def title_dict(title):
    return {
        'id': title.id, 'tmdb_type': title.tmdb_type, 'tmdb_id': title.tmdb_id,
        'name': title.name, 'year': title.year, 'end_year': title.end_year,
        'poster': poster(title, 'w154'), 'season_count': title.season_count,
        'collection_id': title.collection_id, 'collection_name': title.collection_name,
        'certification': title.certification, 'hidden': title.hidden,
    }


def clean_formats(value):
    """['Digital', 'Blu-ray'] or 'Blu-ray,Digital' -> ['Blu-ray', 'Digital'], in shelf order."""
    if isinstance(value, str):
        value = value.split(',')
    out = set()
    for f in value or []:
        f = (f or '').strip()
        if f:
            out.add(f if f in FORMATS else 'Other')
    return sorted(out, key=_format_rank)


def item_formats(item):
    return clean_formats(item.format)


def item_chips(item):
    """What the shelf shows for an item: 'Blu-ray', and 'Digital' or the store's name."""
    return [STORE_SHORT.get(item.store or DEFAULT_STORE, 'Digital') if f == 'Digital' else FORMAT_SHORT.get(f, f)
            for f in item_formats(item)]


def title_formats(title):
    """(formats, chips) across every copy of a title: formats for the filters,
    chips for the cards. A Movies Anywhere copy and an Apple copy show both."""
    formats, chips = set(), []
    for c in sorted(title.copies, key=lambda c: c.item.id):
        formats.update(item_formats(c.item))
        for chip in item_chips(c.item):
            if chip not in chips:
                chips.append(chip)
    formats = sorted(formats, key=_format_rank)
    order = {FORMAT_SHORT.get(f, f): i for i, f in enumerate(FORMATS)}
    digital = order['Digital']
    chips.sort(key=lambda c: order.get(c, digital))
    return [FORMAT_SHORT.get(f, f) for f in formats], chips


def format_label(item):
    """'Blu-ray + Digital (Apple TV)' for admin lists."""
    parts = []
    for f in item_formats(item):
        if f == 'Digital' and item.store and item.store != DEFAULT_STORE:
            f = f'Digital ({item.store})'
        parts.append(f)
    return ' + '.join(parts) or None


def item_dict(item):
    return {
        'id': item.id, 'name': item.name, 'formats': item_formats(item), 'store': item.store,
        'format': format_label(item), 'upc': item.upc,
        'location': item.location, 'notes': item.notes,
        'contents': [dict(title_dict(c.title), seasons=c.seasons,
                          seasons_text=seasons_text(c.seasons),
                          season_parts=season_parts(c.seasons)) for c in item.contents],
    }


# ---- The shelf ----

def _format_rank(fmt):
    return FORMATS.index(fmt) if fmt in FORMATS else len(FORMATS)


def collection_sort_name(name):
    """'The Lord of the Rings Collection' -> 'lord of the rings';
    'Teenage Mutant Ninja Turtles (Original) Collection' -> 'teenage mutant ninja turtles'."""
    name = re.sub(r'\([^)]*\)', ' ', name or '')
    name = re.sub(r'\s+collection\s*$', '', name.strip(), flags=re.I)
    return sort_name(name)


# Films with no place yet in a custom group go after the placed ones, by year
UNPLACED = 100000


class ShelfOrder:
    """Where each title shelves, for the A-Z sort: (key, rank). Loads the custom
    groups once, so a whole shelf can be sorted without a query per title."""

    def __init__(self):
        self.groups = {g.id: g for g in ShelfGroup.query.all()}
        self.by_collection = {c.collection_id: c.group_id for c in ShelfGroupCollection.query.all()}
        self.placed = {p.title_id: (p.group_id, p.position) for p in ShelfGroupTitle.query.all()}

    def group_of(self, title):
        if title.id in self.placed:
            return self.placed[title.id][0]
        return self.by_collection.get(title.collection_id) if title.collection_id else None

    def key(self, title):
        group_id = self.group_of(title)
        if group_id:
            placed = self.placed.get(title.id)
            rank = placed[1] if placed and placed[0] == group_id else UNPLACED + (title.year or 0)
            return sort_name(self.groups[group_id].name), rank
        if title.collection_name:     # untouched collections: release order
            return collection_sort_name(title.collection_name), title.year or 0
        return title.sort_name or sort_name(title.name), title.year or 0


def shelf_sort(title, order=None):
    return (order or ShelfOrder()).key(title)[0]


def shelf_card(title, order=None):
    """A title as the shelf page and the TV show it: what we have it on, merged
    across every item it's in. Pass a ShelfOrder when building many cards."""
    sort_key, rank = (order or ShelfOrder()).key(title)
    formats, chips = title_formats(title)
    owned = owned_text(title)
    years = (f'{title.year}–{title.end_year}' if title.end_year and title.end_year != title.year
             else (f'{title.year}–' if title.tmdb_type == 'tv' and title.year else title.year))
    added = max((c.item.date_added for c in title.copies), default=title.date_added)
    return {
        'id': title.id, 'kind': title.tmdb_type, 'tmdb_id': title.tmdb_id,
        'name': title.name, 'sort': sort_key, 'rank': rank,
        'year': title.year, 'years': str(years) if years else None,
        'poster': poster(title, 'w342'),
        'formats': formats,
        'chips': chips,
        'seasons': owned,
        'runtime': title.runtime, 'certification': title.certification,
        'people': title.people, 'genres': title.genres,
        'collection': title.collection_name,
        'added': added.isoformat() if added else None,
        'url': title_url(title),
    }


def runtime_text(minutes):
    if not minutes:
        return None
    h, m = divmod(minutes, 60)
    return f'{h}h {m}m' if h and m else (f'{h}h' if h else f'{m}m')


def title_payload(title):
    """A title for the bar TV, shaped like a release so the screensaver can show it."""
    card = shelf_card(title)
    if title.tmdb_type == 'movie':
        line = f'Directed by {title.people}' if title.people else ''
        meta = [card['years'], runtime_text(title.runtime), title.certification]
    else:
        line = f'Created by {title.people}' if title.people else ''
        meta = [card['years'], card['seasons'], title.certification]
    return {
        'kind': 'movie',
        'id': title.id,
        'title': title.name,
        'artist': line,
        'release_year': None,
        'meta': ' · '.join(str(m) for m in meta if m),
        'cover_image_url': poster(title, 'w780'),
        'backdrop_image_url': image(title.backdrop_path, 'w1280'),
        'chips': card['chips'],
        'formats': [],
        'tracklist': [],
    }


# ---- Shelf groups (admin) ----

def _brief(title):
    return {'id': title.id, 'name': title.name, 'year': title.year,
            'poster': poster(title, 'w154'), 'kind': title.tmdb_type,
            'collection_id': title.collection_id, 'collection_name': title.collection_name}


def default_group_name(collection_name):
    name = re.sub(r'\s*\([^)]*\)', '', collection_name or '').strip()
    return re.sub(r'\s+collection$', '', name, flags=re.I) or collection_name


def groups_state():
    """Everything the shelf-order page needs: custom groups in their order, the
    collections still in release order, and every owned title (to add loose ones)."""
    order = ShelfOrder()
    owned = Title.query.filter(Title.copies.any()).all()
    owned.sort(key=lambda t: order.key(t))
    groups = []
    for g in sorted(order.groups.values(), key=lambda g: sort_name(g.name)):
        sources = {c.collection_id for c in g.collections}
        titles = [dict(_brief(t), via_collection=t.collection_id in sources)
                  for t in owned if order.group_of(t) == g.id]
        groups.append({'id': g.id, 'name': g.name, 'titles': titles,
                       'collections': [{'id': c.collection_id, 'name': c.collection_name}
                                       for c in sorted(g.collections, key=lambda c: c.collection_name or '')]})
    collections = {}
    for t in owned:
        if t.collection_id and order.group_of(t) is None:
            c = collections.setdefault(t.collection_id, {'id': t.collection_id, 'name': t.collection_name,
                                                         'group_name': default_group_name(t.collection_name),
                                                         'titles': []})
            c['titles'].append(_brief(t))
    return {
        'groups': groups,
        'collections': sorted(collections.values(), key=lambda c: collection_sort_name(c['name'])),
        'titles': [dict(_brief(t), group_id=order.group_of(t)) for t in owned],
    }


def save_group(data, group=None):
    """{name, collections: [{id, name}], order: [title ids]} -> the group. A
    collection or title already in another group moves to this one."""
    name = (data.get('name') or '').strip()[:200]
    if not name:
        raise MovieError('Give the group a name')
    collections = data.get('collections') or []
    order = [int(t) for t in data.get('order') or []]
    if not collections and not order:
        raise MovieError('Put at least one film in the group')
    if group is None:
        group = ShelfGroup(name=name, created_at=_now())
        db.session.add(group)
        db.session.flush()
    group.name = name
    ShelfGroupCollection.query.filter_by(group_id=group.id).delete()
    ShelfGroupTitle.query.filter_by(group_id=group.id).delete()
    ids = [int(c['id']) for c in collections]
    if ids:
        ShelfGroupCollection.query.filter(ShelfGroupCollection.collection_id.in_(ids)).delete(synchronize_session=False)
    if order:
        ShelfGroupTitle.query.filter(ShelfGroupTitle.title_id.in_(order)).delete(synchronize_session=False)
    for c in collections:
        db.session.add(ShelfGroupCollection(group_id=group.id, collection_id=int(c['id']),
                                            collection_name=(c.get('name') or '')[:300] or None))
    seen = set()
    for position, title_id in enumerate(order):
        if title_id in seen or not db.session.get(Title, title_id):
            continue
        seen.add(title_id)
        db.session.add(ShelfGroupTitle(group_id=group.id, title_id=title_id, position=position))
    db.session.commit()
    _drop_empty_groups()
    return group


def delete_group(group):
    """Back to TMDB's collections, in release order."""
    ShelfGroupCollection.query.filter_by(group_id=group.id).delete()
    ShelfGroupTitle.query.filter_by(group_id=group.id).delete()
    db.session.delete(group)
    db.session.commit()


def _drop_empty_groups():
    """Moving everything out of a group leaves it empty: tidy it away."""
    for g in ShelfGroup.query.all():
        if not g.collections and not g.placements:
            db.session.delete(g)
    db.session.commit()


# ---- Schema ----

def ensure_columns():
    """Items took one format; now a list ('Blu-ray,Digital'), and digital copies
    name their store. Widen the column, add store, and read stores out of the
    old free-text location of digital items. Safe to run on every start."""
    import sqlalchemy as sa
    inspector = sa.inspect(db.engine)
    if not inspector.has_table('video_items'):
        return
    cols = {c['name']: c for c in inspector.get_columns('video_items')}
    if db.engine.dialect.name == 'postgresql':
        length = getattr(cols['format']['type'], 'length', None)
        if length and length < 120:
            with db.engine.begin() as conn:
                conn.execute(sa.text('ALTER TABLE video_items ALTER COLUMN format TYPE VARCHAR(120)'))
    if db.engine.dialect.name == 'postgresql' and inspector.has_table('video_item_titles'):
        vit = {c['name']: c for c in inspector.get_columns('video_item_titles')}
        if getattr(vit['seasons']['type'], 'length', None):     # episode ranges need room
            with db.engine.begin() as conn:
                conn.execute(sa.text('ALTER TABLE video_item_titles ALTER COLUMN seasons TYPE TEXT'))
    if 'store' in cols:
        return
    try:
        with db.engine.begin() as conn:
            conn.execute(sa.text('ALTER TABLE video_items ADD COLUMN store VARCHAR(40)'))
    except Exception:
        if 'store' not in {c['name'] for c in sa.inspect(db.engine).get_columns('video_items')}:
            raise
        return      # another worker added it, and backfills
    with db.engine.begin() as conn:
        rows = conn.execute(sa.text("SELECT id, location FROM video_items WHERE format = 'Digital'")).fetchall()
        for item_id, location in rows:
            store = next((s for pattern, s in STORE_PATTERNS if re.search(pattern, location or '', re.I)),
                         DEFAULT_STORE)
            conn.execute(sa.text('UPDATE video_items SET store = :s WHERE id = :i'), {'s': store, 'i': item_id})
