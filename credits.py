"""Credit lines for releases with more than one artist.

A release is filed under one artist (the first Discogs lists), which decides
where it sorts. When Discogs credits several, the sync saves them as
ReleaseCredit rows, and the credit line names them all, linking the ones that
have a page here.
"""
from markupsafe import Markup, escape


def _joiner(join_text):
    j = (join_text or '').strip()
    if not j:
        return ' & '
    if j == ',':
        return ', '
    return f' {j} '


def credit_parts(release):
    """[{'name', 'artist_id' (None if no page here), 'join'}] for a release with
    several credited artists; [] for the usual one, so callers show it as before."""
    from models import db, Artist
    filed = release.artist
    credits = release.credits
    # Duos that have their own artist page here (Paul & Linda McCartney) keep it
    if len(credits) < 2 or filed.members:
        return []

    parts = []
    for i, c in enumerate(credits):
        if i == 0:
            artist = filed
        else:
            artist = None
            if c.discogs_artist_id:
                artist = Artist.query.filter_by(discogs_artist_id=c.discogs_artist_id).first()
            if artist is None:
                artist = Artist.query.filter(db.func.lower(Artist.name) == c.name.lower()).first()
        linked = artist is not None and (i == 0 or not artist.hidden)
        parts.append({
            'name': (artist.display_name or artist.name) if artist else c.name,
            'artist_id': artist.id if linked else None,
            'join': _joiner(c.join_text) if i < len(credits) - 1 else '',
        })
    return parts


def credit_html(release):
    parts = credit_parts(release)
    if not parts:
        return Markup('<a href="/artist/{}" class="artist-link">{}</a>').format(release.artist.id, release.artist.name)
    out = []
    for p in parts:
        if p['artist_id']:
            out.append(Markup('<a href="/artist/{}" class="artist-link">{}</a>').format(p['artist_id'], p['name']))
        else:
            out.append(escape(p['name']))
        out.append(escape(p['join']))
    return Markup('').join(out)


def credit_text(release):
    parts = credit_parts(release)
    if not parts:
        return release.artist.display_name or release.artist.name
    return ''.join(p['name'] + p['join'] for p in parts)


def credited_releases(artist_ids, discogs_ids, names):
    """Releases crediting any of these artists other than first (the one filed under)."""
    from models import db, Release, ReleaseCredit
    match = []
    if discogs_ids:
        match.append(ReleaseCredit.discogs_artist_id.in_(discogs_ids))
    if names:
        match.append(db.func.lower(ReleaseCredit.name).in_([n.lower() for n in names]))
    if not match:
        return []
    return (Release.query.join(ReleaseCredit)
            .filter(ReleaseCredit.position > 0, db.or_(*match))
            .filter(Release.artist_id.notin_(artist_ids), Release.hidden == False)
            .distinct().all())
