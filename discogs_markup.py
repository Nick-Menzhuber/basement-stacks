"""Discogs profile markup, in one place.

Discogs writes links into profile text as tags:
    [a=Artist Name]  [a12345]     artist, by name or id (or both: [a12345=Name])
    [l=Label Name]   [l12345]     label
    [r12345] [r=12345]            a specific release
    [m12345] [m=12345]            a master release
    [url=https://...]text[/url]   a web link
    [b] [i] [u] and closers       formatting

Two steps:
  * resolve_ids()  runs at sync time. Bare ids mean nothing without asking
    Discogs, so it swaps them for names/titles while it has the API handy
    ([a12345] -> [a=Name], [m123] -> [m=123|Title]). Markup is otherwise kept,
    so render() can still link things you own.
  * render()       runs when a page is drawn. Anything in your collection becomes
    a link to its page here; everything else becomes plain text. The result is
    HTML-escaped and safe to drop into a template.
"""
import re

from markupsafe import Markup, escape

TOKEN = re.compile(
    r'\[(?P<kind>[almr])(?P<id>\d*)(?:=(?P<val>[^\]]+))?\]'
    r'|\[url=(?P<url>[^\]]*)\](?P<urltext>.*?)\[/url\]'
    r'|\[/?[biu]\]',
    re.S,
)


def clean_name(name):
    """'John Smith (2)' -> 'John Smith' (Discogs' disambiguation suffix)."""
    return re.sub(r'\s*\(\d+\)\s*$', '', name or '').strip()


def _split_titled(val):
    """'123|Some Title' -> ('123', 'Some Title'); '123' -> ('123', None)."""
    if '|' in val:
        id_, title = val.split('|', 1)
        return id_.strip(), title.strip() or None
    return val.strip(), None


# ---------------------------------------------------------------------------
# Sync time
# ---------------------------------------------------------------------------

def resolve_ids(text, lookup):
    """Replace bare-id tags with names, so nothing depends on ids later.

    lookup(kind, id) returns a name/title or None; kind is 'a', 'l', 'r' or 'm'.
    The sync passes a cached Discogs lookup.
    """
    if not text:
        return text

    def swap(m):
        kind = m.group('kind')
        if not kind:
            return m.group(0)
        id_ = m.group('id')
        val = m.group('val')
        if not id_ and not val:
            return m.group(0)
        if val and kind in 'al':
            return m.group(0)       # already has a name
        if not id_:
            if val.isdigit():
                id_ = val           # [r=123] / [m=123] are ids too
            else:
                return m.group(0)   # already resolved: [m=123|Title]
        name = lookup(kind, id_)
        if kind in 'al':
            return f'[{kind}={clean_name(name)}]' if name else ''
        return f'[{kind}={id_}|{name}]' if name else f'[{kind}={id_}]'

    return TOKEN.sub(swap, text)


# ---------------------------------------------------------------------------
# Page time
# ---------------------------------------------------------------------------

def _link(href, text):
    return Markup('<a href="{}" class="profile-link">{}</a>').format(href, text)


def render(text):
    """Profile text -> safe HTML, linking anything that's in the collection."""
    if not text:
        return text
    from models import db, Artist, Release, Format

    def artist_by_name(name):
        return Artist.query.filter(db.func.lower(Artist.name) == name.lower()).first()

    def release_for(kind, id_):
        if kind == 'm':
            return Release.query.filter_by(master_id=id_).first()
        return (Release.query.filter_by(discogs_id=id_).first()
                or Release.query.join(Format).filter(Format.discogs_release_id == id_).first())

    out = []
    pos = 0
    for m in TOKEN.finditer(text):
        out.append(escape(text[pos:m.start()]))
        pos = m.end()
        kind = m.group('kind')

        if m.group('url') is not None:
            url, label = m.group('url').strip(), m.group('urltext')
            if url.startswith(('http://', 'https://')):
                out.append(Markup('<a href="{}" target="_blank" rel="noopener">{}</a>')
                           .format(url, label or url))
            else:
                out.append(escape(label))
        elif kind == 'a':
            artist = None
            if m.group('id'):
                artist = Artist.query.filter_by(discogs_artist_id=m.group('id')).first()
            if artist is None and m.group('val'):
                artist = artist_by_name(clean_name(m.group('val')))
            if artist and not artist.hidden:
                out.append(_link(f'/artist/{artist.id}', artist.display_name or artist.name))
            elif artist:
                out.append(escape(artist.display_name or artist.name))  # hidden: named, not linked
            elif m.group('val'):
                out.append(escape(clean_name(m.group('val'))))
        elif kind == 'l':
            if m.group('val'):
                out.append(escape(clean_name(m.group('val'))))
        elif kind in ('r', 'm'):
            id_, title = _split_titled(m.group('val')) if m.group('val') else (m.group('id'), None)
            id_ = m.group('id') or id_
            release = release_for(kind, id_) if id_ and id_.isdigit() else None
            if release and not release.hidden:
                out.append(_link(f'/release/{release.id}', release.title))
            elif title:
                out.append(escape(title))
        # [b] [i] [u] and their closers: dropped

    out.append(escape(text[pos:]))
    return Markup('').join(out)
