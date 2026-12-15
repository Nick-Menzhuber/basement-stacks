"""Books: look up by ISBN or title/author, then save a copy to the shelf.

Open Library is the main source (no key needed). Google Books fills in when Open
Library has nothing, or is missing authors or a cover. Covers are downloaded and
stored in the database, like the screensaver photos: the repo is public and
Railway's disk is wiped on every deploy.

A Book row is one copy we own. It keeps the Open Library work ID (the book, in any
edition) apart from the edition ID (this printing), the way a release keeps its
Discogs master ID apart from its release ID.
"""
import io
import os
import re
from datetime import date, datetime, timezone
from urllib.parse import urlparse

import requests
from PIL import Image, ImageOps

try:  # phone photos of covers arrive as HEIC
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

import sqlalchemy as sa

from models import db, Book, Reading, BookZone

OL = 'https://openlibrary.org'
COVERS = 'https://covers.openlibrary.org'
GOOGLE = 'https://www.googleapis.com/books/v1/volumes'

# Open Library asks heavy users for a User-Agent it can get in touch through.
# The same contact the MusicBrainz client uses, if one is set on the server.
_contact = os.environ.get('MUSICBRAINZ_CONTACT')
HEADERS = {'User-Agent': 'BasementStacks/1.0' + (f' ( {_contact} )' if _contact else '')}
TIMEOUT = 12

COVER_SIZE = 900     # longest edge, px
THUMB_SIZE = 240
MAX_PIXELS = 80_000_000

# Hosts a cover may be downloaded from (the browser sends the URL it previewed)
COVER_HOSTS = {'covers.openlibrary.org', 'books.google.com', 'books.googleusercontent.com'}

CONDITIONS = ['Fine', 'Very good', 'Good', 'Fair', 'Poor']
FORMATS = ['Hardcover', 'Paperback', 'Mass market paperback', 'Trade paperback',
           'E-book', 'Audiobook', 'Other']
DIGITAL_FORMATS = ['E-book', 'Audiobook']


class BookError(ValueError):
    pass


# ---- ISBNs ----

def _isbn10_ok(s):
    total = sum((10 - i) * (10 if c == 'X' else int(c)) for i, c in enumerate(s))
    return total % 11 == 0


def _isbn13_check(first12):
    total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(first12))
    return str((10 - total % 10) % 10)


def normalize_isbn(text):
    """Typed or scanned text -> ISBN-13, or None if it isn't a valid ISBN.
    Takes ISBN-10s, hyphens and spaces, and the 5-digit price add-on some
    scanners read off the barcode along with it."""
    s = re.sub(r'[^0-9Xx]', '', text or '').upper()
    if len(s) in (17, 18) and s[:3] in ('978', '979'):
        s = s[:13]                       # EAN-13 + price add-on
    if len(s) == 10 and re.fullmatch(r'\d{9}[\dX]', s) and _isbn10_ok(s):
        core = '978' + s[:9]
        return core + _isbn13_check(core)
    if len(s) == 13 and s.isdigit() and s[:3] in ('978', '979') and _isbn13_check(s[:12]) == s[12]:
        return s
    return None


def isbn10_of(isbn13):
    if not isbn13 or not isbn13.startswith('978'):
        return None
    core = isbn13[3:12]
    total = sum((10 - i) * int(c) for i, c in enumerate(core))
    check = (11 - total % 11) % 11
    return core + ('X' if check == 10 else str(check))


# ---- Fetching ----

def _get_json(url, **params):
    try:
        r = requests.get(url, params=params or None, headers=HEADERS, timeout=TIMEOUT)
    except requests.RequestException:
        raise BookError("Couldn't reach the book database. Try again in a moment?")
    if r.status_code == 404:
        return None
    if r.status_code == 429:
        raise BookError('The book database says slow down. Try again in a minute.')
    if not r.ok:
        raise BookError(f'The book database had a problem ({r.status_code}). Try again?')
    try:
        return r.json()
    except ValueError:
        return None


def _key_id(key):
    """'/works/OL123W' -> 'OL123W'"""
    return key.rsplit('/', 1)[-1] if key else None


def _text(value):
    """Open Library text fields are either a string or {'type': ..., 'value': ...}."""
    if isinstance(value, dict):
        value = value.get('value')
    return value.strip() if isinstance(value, str) and value.strip() else None


def _year(date_text):
    m = re.search(r'\b(1[4-9]\d\d|20\d\d)\b', date_text or '')
    return int(m.group(1)) if m else None


def _format(physical):
    p = (physical or '').lower()
    if 'audio' in p or 'mp3' in p:
        return 'Audiobook'
    if 'ebook' in p or 'e-book' in p or 'electronic' in p or 'kindle' in p or 'epub' in p:
        return 'E-book'
    if 'mass market' in p:
        return 'Mass market paperback'
    if 'trade' in p and 'paper' in p:
        return 'Trade paperback'
    if 'hard' in p or 'cloth' in p:
        return 'Hardcover'
    if 'paper' in p or 'soft' in p:
        return 'Paperback'
    return None


def _author_names(keys):
    names = []
    for key in keys[:6]:
        author = _get_json(f'{OL}{key}.json')
        if author and author.get('name'):
            names.append(author['name'])
    return names


def _blank(isbn=None):
    return {
        'title': None, 'subtitle': None, 'authors': [], 'publisher': None,
        'publish_year': None, 'pages': None, 'format': None,
        'isbn13': isbn, 'isbn10': isbn10_of(isbn) if isbn else None,
        'ol_work_id': None, 'ol_edition_id': None, 'google_id': None,
        'first_published': None, 'description': None, 'subjects': [],
        'cover_url': None, 'source': None,
        'series': None, 'series_number': None, 'height': None,
    }


def _from_open_library(isbn):
    edition = _get_json(f'{OL}/isbn/{isbn}.json')
    if not edition or edition.get('type', {}).get('key') == '/type/redirect':
        return None
    book = _blank(isbn)
    book['source'] = 'Open Library'
    book['title'] = edition.get('title')
    book['subtitle'] = edition.get('subtitle')
    book['publisher'] = (edition.get('publishers') or [None])[0]
    book['publish_year'] = _year(edition.get('publish_date'))
    book['pages'] = edition.get('number_of_pages')
    book['format'] = _format(edition.get('physical_format'))
    book['ol_edition_id'] = _key_id(edition.get('key'))
    book['isbn10'] = (edition.get('isbn_10') or [book['isbn10']])[0]
    book['description'] = _text(edition.get('description'))
    book['series'], book['series_number'] = parse_series(edition.get('series'))
    book['height'] = parse_height(edition.get('physical_dimensions'))
    covers = [c for c in edition.get('covers') or [] if c and c > 0]

    work = None
    if edition.get('works'):
        book['ol_work_id'] = _key_id(edition['works'][0].get('key'))
        work = _get_json(f'{OL}/works/{book["ol_work_id"]}.json')

    author_keys = [a['key'] for a in edition.get('authors') or [] if a.get('key')]
    if work:
        if not author_keys:
            author_keys = [a['author']['key'] for a in work.get('authors') or []
                           if isinstance(a.get('author'), dict) and a['author'].get('key')]
        book['description'] = book['description'] or _text(work.get('description'))
        book['subjects'] = [s for s in work.get('subjects') or []
                            if isinstance(s, str) and ':' not in s][:12]
        book['first_published'] = _year(work.get('first_publish_date'))
        if not covers:
            covers = [c for c in work.get('covers') or [] if c and c > 0]
    book['authors'] = _author_names(author_keys)
    if not book['first_published']:
        try:   # the work record often lacks it; search has it worked out
            hit = (_get_json(f'{OL}/search.json', isbn=isbn, fields='first_publish_year', limit=1) or {})
            book['first_published'] = ((hit.get('docs') or [{}])[0]).get('first_publish_year')
        except BookError:
            pass

    if covers:
        book['cover_url'] = f'{COVERS}/b/id/{covers[0]}-L.jpg'
    return book


SERIES_NUMBER = re.compile(r'^(.*?)[\s,;:\-–(]*(?:\b(?:part|book|bk\.?|vol\.?|volume|no\.?|number)\s*|#\s*)?'
                           r'(\d+(?:\.\d+)?)\s*\)?\s*\.?$', re.I)


def parse_series(values):
    """Open Library's series field -> (name, number): 'Discworld (4)',
    'Discworld, part 10', 'Discworld #4', 'Discworld ; 4' all give
    ('Discworld', '4')."""
    if isinstance(values, str):
        values = [values]
    for value in values or []:
        value = re.sub(r'\s+', ' ', str(value)).strip().strip(';,.').strip()
        if not value:
            continue
        m = SERIES_NUMBER.match(value)
        if m and m.group(1).strip():
            return m.group(1).strip(' ,;:-–(')[:200], m.group(2)
        return value[:200], None
    return None, None


def parse_height(text):
    """'6.7 x 4.1 x 0.9 inches' -> 6.7; '24 x 16 x 3 centimeters' -> 9.4.
    The longer of the first two numbers is the height."""
    if not text:
        return None
    nums = [float(n) for n in re.findall(r'\d+(?:\.\d+)?', str(text))]
    if len(nums) < 2:
        return None
    h = max(nums[0], nums[1])
    if re.search(r'\b(cm|centimet)', str(text), re.I):
        h = h / 2.54
    elif re.search(r'\bmm\b|millimet', str(text), re.I):
        h = h / 25.4
    return round(h, 1) if 3 <= h <= 30 else None


def _google_params(q):
    params = {'q': q, 'maxResults': 5, 'printType': 'books'}
    if os.environ.get('GOOGLE_BOOKS_API_KEY'):
        params['key'] = os.environ['GOOGLE_BOOKS_API_KEY']
    return params


def _google_cover(info):
    links = info.get('imageLinks') or {}
    url = links.get('thumbnail') or links.get('smallThumbnail')
    if not url:
        return None
    url = url.replace('http://', 'https://').replace('&edge=curl', '')
    return re.sub(r'zoom=\d', 'zoom=1', url)


def _from_google_volume(item, isbn=None):
    info = item.get('volumeInfo') or {}
    ids = {i.get('type'): i.get('identifier') for i in info.get('industryIdentifiers') or []}
    book = _blank(isbn or normalize_isbn(ids.get('ISBN_13') or ids.get('ISBN_10') or ''))
    book['source'] = 'Google Books'
    book['google_id'] = item.get('id')
    book['title'] = info.get('title')
    book['subtitle'] = info.get('subtitle')
    book['authors'] = info.get('authors') or []
    book['publisher'] = info.get('publisher')
    book['publish_year'] = _year(info.get('publishedDate'))
    book['pages'] = info.get('pageCount') or None
    book['description'] = info.get('description')
    book['subjects'] = info.get('categories') or []
    book['cover_url'] = _google_cover(info)
    return book


def _from_google(isbn):
    try:
        data = _get_json(GOOGLE, **_google_params(f'isbn:{isbn}'))
    except BookError:
        return None          # Google is only the backup: don't fail the lookup over it
    items = (data or {}).get('items') or []
    return _from_google_volume(items[0], isbn) if items else None


def lookup_isbn(isbn):
    """ISBN-13 -> book dict (see _blank), or None if neither source knows it."""
    book = _from_open_library(isbn)
    if book and book['title'] and book['authors'] and book['cover_url']:
        return book
    google = _from_google(isbn)
    if not book:
        return google
    if google:   # fill the gaps in a thin Open Library record
        for field in ('title', 'subtitle', 'publisher', 'publish_year', 'pages',
                      'description', 'cover_url', 'google_id'):
            book[field] = book[field] or google[field]
        book['authors'] = book['authors'] or google['authors']
        book['subjects'] = book['subjects'] or google['subjects']
        book['source'] = 'Open Library + Google Books'
    return book


SEARCH_FIELDS = ('key,title,subtitle,author_name,first_publish_year,cover_i,'
                 'edition_count,publisher')


def search(title=None, author=None):
    """Title and/or author -> up to 12 matches, for books with no ISBN (or none
    that the databases know). Results are works, not a particular edition."""
    params = {'limit': 12, 'fields': SEARCH_FIELDS}
    if title:
        params['title'] = title
    if author:
        params['author'] = author
    data = _get_json(f'{OL}/search.json', **params) or {}
    results = []
    for doc in data.get('docs') or []:
        book = _blank()
        book['source'] = 'Open Library'
        book['title'] = doc.get('title')
        book['subtitle'] = doc.get('subtitle')
        book['authors'] = (doc.get('author_name') or [])[:6]
        book['first_published'] = doc.get('first_publish_year')
        book['ol_work_id'] = _key_id(doc.get('key'))
        book['edition_count'] = doc.get('edition_count')
        if doc.get('cover_i'):
            book['cover_url'] = f'{COVERS}/b/id/{doc["cover_i"]}-L.jpg'
        results.append(book)
    if results:
        return results
    q = ' '.join(filter(None, [f'intitle:{title}' if title else None,
                               f'inauthor:{author}' if author else None]))
    try:
        data = _get_json(GOOGLE, **_google_params(q)) or {}
    except BookError:
        return []
    return [_from_google_volume(item) for item in data.get('items') or []]


def work_details(work_id):
    """Description and subjects for a work picked from search results."""
    work = _get_json(f'{OL}/works/{work_id}.json') or {}
    return {
        'description': _text(work.get('description')),
        'subjects': [s for s in work.get('subjects') or [] if isinstance(s, str) and ':' not in s][:12],
    }


# ---- Covers ----

def _jpeg(img, quality):
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=quality, optimize=True, progressive=True)
    return buf.getvalue()


def process_cover(stream):
    """Image file or bytes stream -> (cover_jpeg, thumb_jpeg)."""
    try:
        img = Image.open(stream)
        if img.width * img.height > MAX_PIXELS:
            raise BookError('That image is too big')
        img = ImageOps.exif_transpose(img)
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGBA')
            flat = Image.new('RGB', img.size, (255, 255, 255))
            flat.paste(img, mask=img.split()[-1])
            img = flat
        img = img.convert('RGB')
    except BookError:
        raise
    except Exception:
        raise BookError("That doesn't look like an image")
    if img.width < 40 or img.height < 40:
        raise BookError('That cover is too small to use')   # placeholder pixels
    cover = img.copy()
    cover.thumbnail((COVER_SIZE, COVER_SIZE), Image.LANCZOS)
    thumb = img.copy()
    thumb.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.LANCZOS)
    return _jpeg(cover, 85), _jpeg(thumb, 80)


def download_cover(url):
    """Fetch a cover the lookup found. Only from the book databases' own hosts."""
    host = (urlparse(url).hostname or '').lower()
    if urlparse(url).scheme != 'https' or host not in COVER_HOSTS:
        raise BookError("Covers can only come from Open Library or Google Books")
    if host == 'covers.openlibrary.org' and 'default=' not in url:
        url += ('&' if '?' in url else '?') + 'default=false'   # 404, not a blank image
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
    except requests.RequestException:
        raise BookError("Couldn't download the cover")
    if not r.ok:
        raise BookError("Couldn't download the cover")
    return process_cover(io.BytesIO(r.content))


# ---- Saving ----

TEXT_FIELDS = {   # field -> max length
    'title': 500, 'subtitle': 500, 'authors': 500, 'publisher': 300, 'format': 50,
    'isbn13': 13, 'isbn10': 10, 'ol_work_id': 20, 'ol_edition_id': 20, 'google_id': 30,
    'condition': 30, 'location': 200, 'acquired': 300,
    'series': 200, 'series_number': 20,
}
LONG_FIELDS = ('description', 'notes', 'restricted_note')
INT_FIELDS = ('publish_year', 'first_published', 'pages')


def author_sort(authors):
    """'Ursula K. Le Guin, Someone Else' -> 'le guin, ursula k.' for shelving by surname."""
    first = (authors or '').split(',')[0].strip()
    if not first:
        return None
    parts = first.split()
    particles = {'le', 'la', 'de', 'du', 'van', 'von', 'der', 'den', 'da', 'di', 'del', 'st.'}
    suffixes = {'jr.', 'jr', 'sr.', 'sr', 'ii', 'iii', 'iv'}
    while len(parts) > 1 and parts[-1].lower().strip(',') in suffixes:
        parts.pop()
    i = len(parts) - 1
    while i > 1 and parts[i - 1].lower() in particles:
        i -= 1
    surname, given = ' '.join(parts[i:]), ' '.join(parts[:i])
    return (f'{surname}, {given}' if given else surname).lower()[:300]


def _clean(data):
    out = {}
    for field, length in TEXT_FIELDS.items():
        if field in data:
            value = data[field]
            if field == 'authors' and isinstance(value, list):
                value = ', '.join(v for v in value if v)
            value = (str(value).strip() if value is not None else '') or None
            out[field] = value[:length] if value else None
    for field in LONG_FIELDS:
        if field in data:
            out[field] = (str(data[field] or '').strip() or None)
    for field in INT_FIELDS:
        if field in data:
            try:
                out[field] = int(data[field]) if str(data[field] or '').strip() else None
            except (TypeError, ValueError):
                raise BookError(f'{field.replace("_", " ").capitalize()} should be a number')
    if 'subjects' in data:
        subjects = data['subjects']
        if isinstance(subjects, list):
            subjects = ', '.join(s for s in subjects if s)
        out['subjects'] = (subjects or '').strip()[:1000] or None
    if 'isbn13' in out and out['isbn13']:
        isbn = normalize_isbn(out['isbn13'])
        if not isbn:
            raise BookError("That ISBN doesn't check out")
        out['isbn13'] = isbn
        out['isbn10'] = out.get('isbn10') or isbn10_of(isbn)
    return out


# ---- Schema ----

NEW_BOOK_COLUMNS = {   # added after the books table went live
    'owned': 'BOOLEAN NOT NULL DEFAULT TRUE',
    'want_to_read': 'BOOLEAN NOT NULL DEFAULT FALSE',
    # The shelving plan
    'zone_id': 'INTEGER',
    'series': 'VARCHAR(200)',
    'series_number': 'VARCHAR(20)',
    'height': 'FLOAT',
    'read_before': 'BOOLEAN NOT NULL DEFAULT FALSE',
    'restricted': 'BOOLEAN NOT NULL DEFAULT FALSE',
    'restricted_note': 'TEXT',
    'hall_of_fame': 'BOOLEAN NOT NULL DEFAULT FALSE',
}


def ensure_columns():
    """create_all makes new tables but never adds columns to one that exists.
    Add the reading-log columns to books if they're missing. Each is nullable-safe
    with a default, so this is quick, and harmless if two workers race to it."""
    inspector = sa.inspect(db.engine)
    if not inspector.has_table('books'):
        return
    have = {c['name'] for c in inspector.get_columns('books')}
    for name, ddl in NEW_BOOK_COLUMNS.items():
        if name in have:
            continue
        try:
            with db.engine.begin() as conn:
                conn.execute(sa.text(f'ALTER TABLE books ADD COLUMN {name} {ddl}'))
        except Exception:
            # Another worker got there first: fine if the column now exists
            if name not in {c['name'] for c in sa.inspect(db.engine).get_columns('books')}:
                raise


# ---- Reading log ----

def _date(value, label):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise BookError(f'{label} should be a date')


def _readings(rows):
    """The form's reading rows -> Reading objects (unsaved), checked."""
    out = []
    for row in rows or []:
        started = _date(row.get('started'), 'Started')
        finished = _date(row.get('finished'), 'Finished')
        abandoned = bool(row.get('abandoned'))
        notes = (str(row.get('notes') or '').strip() or None)
        rating = row.get('rating')
        try:
            rating = int(rating) if str(rating or '').strip() else None
        except (TypeError, ValueError):
            rating = None
        if rating is not None and not 1 <= rating <= 5:
            rating = None
        if not (started or finished or abandoned or rating or notes):
            continue        # an empty row the form left behind
        if started and finished and finished < started:
            raise BookError('A reading finishes before it starts')
        out.append(Reading(started=started, finished=finished, abandoned=abandoned,
                           rating=rating, notes=notes))
    return out


def reading_status(book):
    """'reading', 'read', 'dnf', 'want' or None, from the latest reading.
    read_before is a read from before the log: it counts, with no date."""
    readings = book.readings
    if readings:
        latest = readings[-1]
        if book.read_before and latest.abandoned and not any(r.finished and not r.abandoned for r in readings):
            return 'read'
    if readings:
        latest = readings[-1]
        if latest.abandoned:
            return 'dnf' if not any(r.finished and not r.abandoned for r in readings) else 'read'
        if latest.finished:
            return 'read'
        return 'reading'
    if book.read_before:
        return 'read'
    return 'want' if book.want_to_read else None


def reading_dict(r):
    return {'id': r.id, 'started': r.started.isoformat() if r.started else None,
            'finished': r.finished.isoformat() if r.finished else None,
            'abandoned': r.abandoned, 'rating': r.rating, 'notes': r.notes}


def save_book(data, book=None, cover_upload=None):
    """Create or update a Book from the admin form. data is the form's JSON;
    cover_upload is an uploaded file stream, which wins over data['cover_url']."""
    fields = _clean(data)
    if book is None:
        if not fields.get('title'):
            raise BookError('A book needs a title')
        book = Book(date_added=datetime.now(timezone.utc).replace(tzinfo=None))
        db.session.add(book)
    elif 'title' in fields and not fields['title']:
        raise BookError('A book needs a title')
    for field, value in fields.items():
        setattr(book, field, value)
    book.author_sort = author_sort(book.authors)
    if 'owned' in data:
        book.owned = bool(data['owned'])
    if 'want_to_read' in data:
        book.want_to_read = bool(data['want_to_read'])
    for flag in ('read_before', 'restricted', 'hall_of_fame'):
        if flag in data:
            setattr(book, flag, bool(data[flag]))
    if 'zone_id' in data:
        zid = data['zone_id']
        book.zone_id = int(zid) if str(zid or '').isdigit() and db.session.get(BookZone, int(zid)) else None
    if 'height' in data:
        try:
            book.height = round(float(data['height']), 1) if str(data['height'] or '').strip() else None
        except (TypeError, ValueError):
            raise BookError('Height should be a number (inches)')
    if 'readings' in data:
        book.readings = _readings(data['readings'])   # the form sends them all
    if book.owned is None:
        book.owned = True
    if book.want_to_read is None:
        book.want_to_read = False
    for flag in ('read_before', 'restricted', 'hall_of_fame'):
        if getattr(book, flag) is None:
            setattr(book, flag, False)

    cover_failed = False
    if cover_upload is not None:
        book.cover, book.cover_thumb = process_cover(cover_upload)
        book.has_cover = True
        book.cover_version = (book.cover_version or 0) + 1
    elif data.get('remove_cover'):
        book.cover = book.cover_thumb = None
        book.has_cover = False
    elif data.get('cover_url'):
        try:
            book.cover, book.cover_thumb = download_cover(data['cover_url'])
            book.has_cover = True
            book.cover_version = (book.cover_version or 0) + 1
        except BookError:
            cover_failed = True    # save the book anyway; a cover can come later
    if book.has_cover is None:
        book.has_cover = False
    db.session.commit()
    return book, cover_failed


def book_dict(book):
    return {
        'id': book.id, 'title': book.title, 'subtitle': book.subtitle,
        'authors': book.authors, 'publisher': book.publisher,
        'publish_year': book.publish_year, 'first_published': book.first_published,
        'pages': book.pages, 'format': book.format,
        'isbn13': book.isbn13, 'isbn10': book.isbn10,
        'ol_work_id': book.ol_work_id, 'ol_edition_id': book.ol_edition_id,
        'google_id': book.google_id,
        'description': book.description, 'subjects': book.subjects,
        'condition': book.condition, 'location': book.location,
        'acquired': book.acquired, 'notes': book.notes,
        'hidden': book.hidden, 'owned': book.owned, 'want_to_read': book.want_to_read,
        'readings': [reading_dict(r) for r in book.readings],
        'status': reading_status(book),
        'times_read': sum(1 for r in book.readings if r.finished and not r.abandoned) + (1 if book.read_before else 0),
        'read_before': book.read_before, 'restricted': book.restricted,
        'restricted_note': book.restricted_note, 'hall_of_fame': book.hall_of_fame,
        'zone_id': book.zone_id, 'series': book.series, 'series_number': book.series_number,
        'height': book.height,
        'last_finished': max((r.finished.isoformat() for r in book.readings if r.finished and not r.abandoned), default=None),
        'rating': next((r.rating for r in reversed(book.readings) if r.rating), None),
        'thumb_url': f'/admin/books/{book.id}/thumb.jpg?v={book.cover_version or 0}' if book.has_cover else None,
    }


def copies_of(isbn13=None, ol_work_id=None):
    """Books already on the shelf that look like the same book: warn before a double."""
    clauses = []
    if isbn13:
        clauses.append(Book.isbn13 == isbn13)
    if ol_work_id:
        clauses.append(Book.ol_work_id == ol_work_id)
    if not clauses:
        return []
    return Book.query.filter(db.or_(*clauses)).order_by(Book.id).all()



# ---- Zones: which piece of furniture a book lives on ----

SUGGEST = {'mass_market': 'Mass-market paperbacks (short)', 'oversize': 'Oversize (tall)'}
MASS_MARKET_MAX = 7.3     # inches tall
OVERSIZE_MIN = 11.0


def zones():
    return BookZone.query.order_by(BookZone.position, BookZone.id).all()


def zone_dict(z, counts=None):
    return {'id': z.id, 'name': z.name, 'place': z.place, 'capacity': z.capacity,
            'suggest': z.suggest, 'count': (counts or {}).get(z.id, 0)}


def zone_counts():
    """Books in each zone: ours, not borrowed or digital."""
    rows = (db.session.query(Book.zone_id, db.func.count(Book.id))
            .filter(Book.owned == True, Book.zone_id.isnot(None),
                    db.or_(Book.format.is_(None), Book.format.notin_(DIGITAL_FORMATS)))
            .group_by(Book.zone_id).all())
    return dict(rows)


def zones_state():
    counts = zone_counts()
    unzoned = (Book.query.filter(Book.owned == True, Book.zone_id.is_(None),
                                 db.or_(Book.format.is_(None), Book.format.notin_(DIGITAL_FORMATS))).count())
    return {'zones': [zone_dict(z, counts) for z in zones()], 'unzoned': unzoned,
            'suggest': SUGGEST}


def save_zones(rows):
    """The zones page sends the whole list, in order: [{id?, name, place,
    capacity, suggest}]. Zones left out are deleted; their books go to no zone."""
    keep = []
    existing = {z.id: z for z in BookZone.query.all()}
    for i, row in enumerate(rows or []):
        name = str(row.get('name') or '').strip()[:100]
        if not name:
            continue
        z = existing.get(int(row['id'])) if str(row.get('id') or '').isdigit() else None
        if z is None:
            z = BookZone()
            db.session.add(z)
        z.name = name
        z.place = str(row.get('place') or '').strip()[:200] or None
        cap = str(row.get('capacity') or '').strip()
        z.capacity = int(cap) if cap.isdigit() else None
        z.suggest = row.get('suggest') if row.get('suggest') in SUGGEST else None
        z.position = i
        keep.append(z)
    db.session.flush()
    gone = [zid for zid in existing if zid not in {z.id for z in keep}]
    if gone:
        Book.query.filter(Book.zone_id.in_(gone)).update({'zone_id': None}, synchronize_session=False)
        BookZone.query.filter(BookZone.id.in_(gone)).delete(synchronize_session=False)
    # One zone per size rule
    seen = set()
    for z in keep:
        if z.suggest in seen:
            z.suggest = None
        elif z.suggest:
            seen.add(z.suggest)
    db.session.commit()
    return zones_state()


def suggest_zone(authors=None, series=None, height=None, fmt=None, exclude_id=None):
    """Where a new book probably goes, and why: with the same series or author
    if we have them zoned; else by size. (None, None) when there's no telling."""
    if fmt in DIGITAL_FORMATS:
        return None, None
    names = {z.id: z for z in zones()}

    def most_common(query):
        rows = (query.filter(Book.zone_id.isnot(None), Book.owned == True)
                .with_entities(Book.zone_id, db.func.count(Book.id)).group_by(Book.zone_id)
                .order_by(db.func.count(Book.id).desc()).all())
        for zid, _ in rows:
            if zid in names:
                return zid
        return None

    base = Book.query
    if exclude_id:
        base = base.filter(Book.id != exclude_id)
    if series:
        zid = most_common(base.filter(db.func.lower(Book.series) == series.lower()))
        if zid:
            return zid, f'with the rest of {series}'
    sort = author_sort(', '.join(authors) if isinstance(authors, list) else authors)
    if sort:
        zid = most_common(base.filter(Book.author_sort == sort))
        if zid:
            return zid, 'with their other books'
    by_size = {z.suggest: z.id for z in names.values() if z.suggest}
    if height and height >= OVERSIZE_MIN and 'oversize' in by_size:
        return by_size['oversize'], f'{height}" tall'
    if 'mass_market' in by_size and (fmt == 'Mass market paperback' or (height and height <= MASS_MARKET_MAX)):
        return by_size['mass_market'], 'mass-market size' if fmt == 'Mass market paperback' else f'{height}" tall'
    return None, None


def mark_read_before(ids):
    """The Already read page: read, no date."""
    n = 0
    for b in Book.query.filter(Book.id.in_([int(i) for i in ids if str(i).isdigit()])):
        if not b.read_before:
            b.read_before = True
            b.want_to_read = False
            n += 1
    db.session.commit()
    return n


# ---- The public Library ----

def _series_key(number):
    try:
        return float(number)
    except (TypeError, ValueError):
        return 9999.0


def library_cards():
    """Our books for the public page: (shelf, restricted). Shows the zone's
    category, never its place, and none of the reading log's dates."""
    zone_list = zones()
    zone_pos = {z.id: i for i, z in enumerate(zone_list)}
    zone_name = {z.id: z.name for z in zone_list}
    rows = (Book.query.options(db.selectinload(Book.readings))
            .filter(Book.owned == True, Book.hidden == False).all())
    shelf, restricted = [], []
    for b in rows:
        digital = b.format in DIGITAL_FORMATS
        category = b.format if digital else zone_name.get(b.zone_id)
        status = reading_status(b)
        card = {
            'id': b.id, 'title': b.title, 'subtitle': b.subtitle, 'authors': b.authors,
            'year': b.first_published or b.publish_year,
            'series': b.series, 'series_number': b.series_number,
            'category': category, 'hof': b.hall_of_fame, 'digital': digital,
            'status': status if status in ('read', 'reading', 'want') else None,
            'cover': f'/books/{b.id}/thumb.jpg?v={b.cover_version or 0}' if b.has_cover else None,
            'added': b.date_added.isoformat() if b.date_added else None,
            'url': f'https://openlibrary.org/works/{b.ol_work_id}' if b.ol_work_id else None,
            # As shelved: zone order, then author, series and number, then title
            'shelf': [zone_pos.get(b.zone_id, 999) if not digital else 1000,
                      b.author_sort or '~', (b.series or '').lower(), _series_key(b.series_number),
                      (b.title or '').lower()],
            'author_sort': b.author_sort or '~',
        }
        (restricted if b.restricted else shelf).append(card)
    categories = [z.name for z in zone_list if any(c['category'] == z.name for c in shelf)]
    categories += [f for f in DIGITAL_FORMATS if any(c['category'] == f for c in shelf)]
    restricted.sort(key=lambda c: c['shelf'])
    return shelf, restricted, categories
