from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

class Artist(db.Model):
    __tablename__ = 'artists'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    sort_name = db.Column(db.String(500), nullable=False)
    search_name = db.Column(db.String(200), nullable=True)
    is_various_artists = db.Column(db.Boolean, default=False)
    discogs_artist_id = db.Column(db.String(50))
    profile = db.Column(db.Text, nullable=True)
    custom_profile = db.Column(db.Text, nullable=True)
    urls = db.Column(db.Text, nullable=True)
    image_url = db.Column(db.String(500), nullable=True)
    videos = db.Column(db.Text, nullable=True)
    birthday = db.Column(db.Date)
    hidden = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    primary_artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=True)
    display_name = db.Column(db.String(200), nullable=True)
    musicbrainz_id = db.Column(db.String(36), nullable=True)
    discography_country = db.Column(db.String(2), nullable=True)
    
    primary_artist = db.relationship('Artist', remote_side=[id], backref=db.backref('aliases', lazy=True))

class Membership(db.Model):
    __tablename__ = 'memberships'

    id = db.Column(db.Integer, primary_key=True)
    artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=False)
    group_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=False)
    begin_date = db.Column(db.Date, nullable=True)
    end_date = db.Column(db.Date, nullable=True)
    is_current = db.Column(db.Boolean, default=True)

    artist = db.relationship('Artist', foreign_keys=[artist_id], backref=db.backref('group_memberships', lazy=True))
    group = db.relationship('Artist', foreign_keys=[group_id], backref=db.backref('members', lazy=True))

class MemberStint(db.Model):
    """One stretch of a member's time in a band, from MusicBrainz (years only).
    Someone who left and rejoined has several. No stints at all: dates unknown."""
    __tablename__ = 'member_stints'

    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=False, index=True)
    artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=False)
    begin_year = db.Column(db.Integer, nullable=True)
    end_year = db.Column(db.Integer, nullable=True)


class MemberSetting(db.Model):
    """Your call on a member of a band: 'show' always, or 'hide'. Kept apart from
    the memberships so no refresh from MusicBrainz or Discogs ever undoes it."""
    __tablename__ = 'member_settings'

    group_id = db.Column(db.Integer, db.ForeignKey('artists.id'), primary_key=True)
    artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), primary_key=True)
    setting = db.Column(db.String(10), nullable=False)   # 'show' | 'hide'


class MusicBrainzLink(db.Model):
    """Where matching an artist to MusicBrainz got to, and when its members were refreshed.
    status: 'matched', 'needs_pick' (several candidates: you choose), 'not_found'."""
    __tablename__ = 'musicbrainz_links'

    artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), primary_key=True)
    status = db.Column(db.String(20), nullable=False)
    candidates = db.Column(db.Text, nullable=True)        # JSON, for 'needs_pick'
    members_source = db.Column(db.String(20), nullable=True)  # 'musicbrainz' | 'discogs'
    checked_at = db.Column(db.DateTime, nullable=False)
    photo_checked_at = db.Column(db.DateTime, nullable=True)

    artist = db.relationship('Artist', backref=db.backref('mb_link', uselist=False, lazy=True))


class Release(db.Model):
    __tablename__ = 'releases'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(500), nullable=False)
    short_title = db.Column(db.String(200), nullable=True)
    sort_title = db.Column(db.String(200), nullable=True)
    artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=False)
    release_year = db.Column(db.Integer, nullable=True)
    release_date = db.Column(db.Date, nullable=True)
    sort_order = db.Column(db.Integer)
    discogs_id = db.Column(db.String(50))
    master_id = db.Column(db.String(50))
    tracklist = db.Column(db.Text)
    individual_tracklist = db.Column(db.Text, nullable=True)
    cover_image_url = db.Column(db.String(500))
    custom_cover_image_url = db.Column(db.String(500))
    release_type = db.Column(db.String(50), default='album')
    is_customized = db.Column(db.Boolean, default=False)
    mood = db.Column(db.String(100))
    genre = db.Column(db.String(100))
    date_added = db.Column(db.DateTime)
    notes = db.Column(db.Text)
    hidden = db.Column(db.Boolean, default=False)
    format_override = db.Column(db.String(50), nullable=True)
    musicbrainz_id = db.Column(db.String(36), nullable=True)
    mb_cover_image_url = db.Column(db.String(500), nullable=True)


    artist = db.relationship('Artist', backref=db.backref('releases', lazy=True))

class Format(db.Model):
    __tablename__ = 'formats'

    id = db.Column(db.Integer, primary_key=True)
    release_id = db.Column(db.Integer, db.ForeignKey('releases.id'), nullable=False)
    format_name = db.Column(db.String(50), nullable=False)
    discogs_release_id = db.Column(db.String(50), nullable=True)
    # This copy's own tracklist, saved by the sync or on first view of its
    # format page, so the page doesn't ask Discogs every time
    tracklist = db.Column(db.Text, nullable=True)

    release = db.relationship('Release', backref=db.backref('formats', lazy=True))

class ArtistAppearance(db.Model):
    __tablename__ = 'artist_appearances'

    id = db.Column(db.Integer, primary_key=True)
    artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=False)
    release_id = db.Column(db.Integer, db.ForeignKey('releases.id'), nullable=False)

    artist = db.relationship('Artist', backref=db.backref('appearances', lazy=True))
    release = db.relationship('Release', backref=db.backref('appearing_artists', lazy=True))

class ReleaseCredit(db.Model):
    """An artist credited on a release Discogs lists under more than one artist
    (Mary Chapin Carpenter & The Mountain Goats). The release stays filed under
    its first artist; these drive the credit line and the other artists' pages."""
    __tablename__ = 'release_credits'

    id = db.Column(db.Integer, primary_key=True)
    release_id = db.Column(db.Integer, db.ForeignKey('releases.id'), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False)
    name = db.Column(db.String(300), nullable=False)
    discogs_artist_id = db.Column(db.String(50), nullable=True, index=True)
    join_text = db.Column(db.String(50), nullable=True)   # what follows this name: '&', ',', 'And'

    release = db.relationship('Release', backref=db.backref(
        'credits', lazy=True, order_by='ReleaseCredit.position', cascade='all, delete-orphan'))


class ScreensaverPhoto(db.Model):
    """A photo for the bar TV screensaver, stored resized in the database (not the
    repo, which is public). The image columns are deferred so lists stay light."""
    __tablename__ = 'screensaver_photos'

    id = db.Column(db.Integer, primary_key=True)
    image = db.deferred(db.Column(db.LargeBinary, nullable=False))   # JPEG, TV-sized
    thumb = db.deferred(db.Column(db.LargeBinary, nullable=False))   # JPEG, for the remote
    width = db.Column(db.Integer)
    height = db.Column(db.Integer)
    active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(db.DateTime, nullable=False)


class DiscographyExclusion(db.Model):
    __tablename__ = 'discography_exclusions'

    id = db.Column(db.Integer, primary_key=True)
    musicbrainz_release_group_id = db.Column(db.String(36), nullable=False)
    artist_id = db.Column(db.Integer, db.ForeignKey('artists.id'), nullable=False)
    reason = db.Column(db.String(200), nullable=True)

    artist = db.relationship('Artist', backref=db.backref('discography_exclusions', lazy=True))

class DisplayState(db.Model):
    """Single-row table (id=1) holding what the bar TV should be showing.

    mode:    'idle' (collection screensaver) or 'now_playing'. Future modes
             (announcement, slideshow, movie) slot in without schema changes.
    payload: JSON text with mode-specific data, e.g. {"release_id": 247}.
    """
    __tablename__ = 'display_state'

    id = db.Column(db.Integer, primary_key=True)
    mode = db.Column(db.String(50), nullable=False, default='idle')
    payload = db.Column(db.Text, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False)


class Announcement(db.Model):
    """A line of text for the screensaver's scrolling banner."""
    __tablename__ = 'announcements'

    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.String(300), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False)


class DisplaySetting(db.Model):
    """Small key/value settings for the bar TV (e.g. banner on/off)."""
    __tablename__ = 'display_settings'

    key = db.Column(db.String(50), primary_key=True)
    value = db.Column(db.String(500), nullable=True)


class Game(db.Model):
    """A board or card game on the shelf, synced from BoardGameGeek."""
    __tablename__ = 'games'

    id = db.Column(db.Integer, primary_key=True)
    bgg_id = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(300), nullable=False)
    year_published = db.Column(db.Integer, nullable=True)
    publisher = db.Column(db.String(200), nullable=True)
    image_url = db.Column(db.String(500), nullable=True)
    custom_image_url = db.Column(db.String(500), nullable=True)
    min_players = db.Column(db.Integer, nullable=True)
    max_players = db.Column(db.Integer, nullable=True)
    min_playtime = db.Column(db.Integer, nullable=True)
    max_playtime = db.Column(db.Integer, nullable=True)
    hidden = db.Column(db.Boolean, nullable=False, default=False)
    date_added = db.Column(db.DateTime, nullable=True)


class Book(db.Model):
    """A book we own: one row per copy. Looked up from Open Library (or Google
    Books) in the admin tool, or typed in by hand for books the databases don't know.
    The cover columns are deferred so lists stay light."""
    __tablename__ = 'books'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(500), nullable=False)
    subtitle = db.Column(db.String(500), nullable=True)
    authors = db.Column(db.String(500), nullable=True)        # 'Name, Name' as credited
    author_sort = db.Column(db.String(300), nullable=True)    # 'le guin, ursula k.'
    publisher = db.Column(db.String(300), nullable=True)
    publish_year = db.Column(db.Integer, nullable=True)       # this edition
    first_published = db.Column(db.Integer, nullable=True)    # the work
    pages = db.Column(db.Integer, nullable=True)
    format = db.Column(db.String(50), nullable=True)
    isbn13 = db.Column(db.String(13), nullable=True, index=True)
    isbn10 = db.Column(db.String(10), nullable=True)
    ol_work_id = db.Column(db.String(20), nullable=True, index=True)    # the book, any edition
    ol_edition_id = db.Column(db.String(20), nullable=True)             # this edition
    google_id = db.Column(db.String(30), nullable=True)
    description = db.Column(db.Text, nullable=True)
    subjects = db.Column(db.String(1000), nullable=True)

    # Our copy
    condition = db.Column(db.String(30), nullable=True)
    location = db.Column(db.String(200), nullable=True)
    acquired = db.Column(db.String(300), nullable=True)       # when / where, free text
    notes = db.Column(db.Text, nullable=True)
    hidden = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Reading log: borrowed books (library, Libby) count too, they just aren't ours.
    # Added after the table went live: books.ensure_columns adds them on startup.
    owned = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    want_to_read = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Shelving plan: the zone it lives in (the sort rule places it inside), its
    # series, height for oversize / mass-market, and the special shelves.
    zone_id = db.Column(db.Integer, nullable=True, index=True)          # BookZone.id
    series = db.Column(db.String(200), nullable=True)
    series_number = db.Column(db.String(20), nullable=True)             # '4', '10.5'
    height = db.Column(db.Float, nullable=True)                         # inches
    read_before = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    restricted = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    restricted_note = db.Column(db.Text, nullable=True)
    hall_of_fame = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())

    cover = db.deferred(db.Column(db.LargeBinary, nullable=True))         # JPEG
    cover_thumb = db.deferred(db.Column(db.LargeBinary, nullable=True))   # JPEG, small
    has_cover = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    cover_version = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    date_added = db.Column(db.DateTime, nullable=False)


class Reading(db.Model):
    """One time through a book: rereads get their own row."""
    __tablename__ = 'book_readings'

    id = db.Column(db.Integer, primary_key=True)
    book_id = db.Column(db.Integer, db.ForeignKey('books.id', ondelete='CASCADE'), nullable=False, index=True)
    started = db.Column(db.Date, nullable=True)
    finished = db.Column(db.Date, nullable=True)
    abandoned = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    rating = db.Column(db.SmallInteger, nullable=True)      # 1-5
    notes = db.Column(db.Text, nullable=True)

    book = db.relationship('Book', backref=db.backref(
        'readings', lazy=True, cascade='all, delete-orphan',
        order_by='(Reading.started.is_(None), Reading.started, Reading.id)'))


class Title(db.Model):
    """A movie or TV show, from TMDB. The shelf shows titles, never boxes: one
    title can be on several discs (Raiders on 4K and DVD), and one disc set can
    hold several titles (the Indiana Jones set)."""
    __tablename__ = 'titles'
    __table_args__ = (db.UniqueConstraint('tmdb_type', 'tmdb_id'),)

    id = db.Column(db.Integer, primary_key=True)
    tmdb_type = db.Column(db.String(5), nullable=False)        # 'movie' or 'tv'
    tmdb_id = db.Column(db.Integer, nullable=False)
    name = db.Column(db.String(300), nullable=False)
    sort_name = db.Column(db.String(300), nullable=True)       # 'raiders of the lost ark', no leading 'the'
    year = db.Column(db.Integer, nullable=True)
    end_year = db.Column(db.Integer, nullable=True)            # TV, once it has ended
    overview = db.Column(db.Text, nullable=True)
    poster_path = db.Column(db.String(100), nullable=True)     # TMDB image path, e.g. '/abc.jpg'
    backdrop_path = db.Column(db.String(100), nullable=True)
    runtime = db.Column(db.Integer, nullable=True)             # minutes (movies)
    season_count = db.Column(db.Integer, nullable=True)        # TV
    genres = db.Column(db.String(300), nullable=True)
    people = db.Column(db.String(300), nullable=True)          # directors, or TV creators
    certification = db.Column(db.String(20), nullable=True)    # US: PG-13, TV-14...
    collection_id = db.Column(db.Integer, nullable=True)       # TMDB collection, e.g. Indiana Jones
    collection_name = db.Column(db.String(300), nullable=True)
    hidden = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    date_added = db.Column(db.DateTime, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=True)


class TitlePoster(db.Model):
    """A poster we supplied, for a title TMDB doesn't have (the movie we made
    in high school). The title's poster_path is 'local:<version>'."""
    __tablename__ = 'title_posters'

    title_id = db.Column(db.Integer, db.ForeignKey('titles.id', ondelete='CASCADE'), primary_key=True)
    image = db.deferred(db.Column(db.LargeBinary, nullable=False))   # JPEG
    thumb = db.deferred(db.Column(db.LargeBinary, nullable=False))   # JPEG, small


class VideoItem(db.Model):
    """A physical thing on the shelf: one disc, or a box set of several."""
    __tablename__ = 'video_items'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(300), nullable=False)           # as on the spine
    format = db.Column(db.String(120), nullable=True)          # '4K Ultra HD,Blu-ray,Digital': one or more
    store = db.Column(db.String(40), nullable=True)            # for Digital: 'Movies Anywhere', 'Apple TV'...
    upc = db.Column(db.String(14), nullable=True, index=True)
    location = db.Column(db.String(200), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    date_added = db.Column(db.DateTime, nullable=False)


class VideoItemTitle(db.Model):
    """What's on an item. seasons is for TV: '1,2,3', or empty for all of it;
    '1:1-13' is episodes 1 to 13 of season 1 (sets sold by story, not season)."""
    __tablename__ = 'video_item_titles'

    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey('video_items.id', ondelete='CASCADE'), nullable=False, index=True)
    title_id = db.Column(db.Integer, db.ForeignKey('titles.id'), nullable=False, index=True)
    seasons = db.Column(db.Text, nullable=True)                 # '1,2' or '1:1-13' (episodes)
    position = db.Column(db.Integer, nullable=False, default=0)

    item = db.relationship('VideoItem', backref=db.backref(
        'contents', lazy=True, order_by='VideoItemTitle.position', cascade='all, delete-orphan'))
    title = db.relationship('Title', backref=db.backref('copies', lazy=True))


class ShelfGroup(db.Model):
    """A run of titles that shelve together in an order we choose: one TMDB
    collection put in story order (Star Wars I-IX), or several merged into one
    (the MCU). Collections nobody has customized need no group: they shelve
    under their own name in release order."""
    __tablename__ = 'shelf_groups'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False)


class ShelfGroupCollection(db.Model):
    """A TMDB collection whose films all belong to a group, including ones added later."""
    __tablename__ = 'shelf_group_collections'

    collection_id = db.Column(db.Integer, primary_key=True)    # a collection is in one group at most
    group_id = db.Column(db.Integer, db.ForeignKey('shelf_groups.id', ondelete='CASCADE'), nullable=False, index=True)
    collection_name = db.Column(db.String(300), nullable=True)

    group = db.relationship('ShelfGroup', backref=db.backref('collections', lazy=True, cascade='all, delete-orphan'))


class ShelfGroupTitle(db.Model):
    """A title's place in a group. Films from a group's collections that have no
    place yet (newly added) go at the end, by year."""
    __tablename__ = 'shelf_group_titles'

    title_id = db.Column(db.Integer, db.ForeignKey('titles.id', ondelete='CASCADE'), primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey('shelf_groups.id', ondelete='CASCADE'), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)

    group = db.relationship('ShelfGroup', backref=db.backref('placements', lazy=True, cascade='all, delete-orphan'))


class ScreensaverExclusion(db.Model):
    """Something that stays on its shelf but never comes up on the bar TV
    screensaver. One table for every kind of thing ('release', 'artist', 'game',
    'title', 'book'...), so a new shelf needs no new columns."""
    __tablename__ = 'screensaver_exclusions'

    kind = db.Column(db.String(20), primary_key=True)
    item_id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False)


class StaffPick(db.Model):
    """Something one of us wants featured on the screensaver, with whose pick it is."""
    __tablename__ = 'staff_picks'

    kind = db.Column(db.String(20), primary_key=True)
    item_id = db.Column(db.Integer, primary_key=True)
    picker = db.Column(db.String(40), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False)


class VideoGame(db.Model):
    """A video game, looked up on IGDB. The shelf shows one card per game per
    platform, from the copies: like an album on vinyl and on CD."""
    __tablename__ = 'video_games'

    id = db.Column(db.Integer, primary_key=True)
    igdb_id = db.Column(db.Integer, unique=True, nullable=False)
    slug = db.Column(db.String(300), nullable=True)
    name = db.Column(db.String(300), nullable=False)
    sort_name = db.Column(db.String(300), nullable=True)
    year = db.Column(db.Integer, nullable=True)
    summary = db.Column(db.Text, nullable=True)
    cover_image_id = db.Column(db.String(50), nullable=True)
    genres = db.Column(db.String(300), nullable=True)
    developer = db.Column(db.String(300), nullable=True)
    publisher = db.Column(db.String(300), nullable=True)
    franchise = db.Column(db.String(300), nullable=True)
    max_players = db.Column(db.Integer, nullable=True)        # on one console
    hidden = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    date_added = db.Column(db.DateTime, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=True)


class VideoGameCopy(db.Model):
    """A copy we have: the game, on which platform, and whether it's digital."""
    __tablename__ = 'video_game_copies'

    id = db.Column(db.Integer, primary_key=True)
    game_id = db.Column(db.Integer, db.ForeignKey('video_games.id', ondelete='CASCADE'), nullable=False, index=True)
    platform_id = db.Column(db.Integer, nullable=False)       # IGDB's platform id
    digital = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    upc = db.Column(db.String(14), nullable=True, index=True)
    location = db.Column(db.String(200), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    date_added = db.Column(db.DateTime, nullable=False)

    game = db.relationship('VideoGame', backref=db.backref(
        'copies', lazy=True, cascade='all, delete-orphan', order_by='VideoGameCopy.id'))


class GameGroup(db.Model):
    """A run of games the Arcade shelves together in A–Z, in an order we set:
    a series in release or story order, or several series merged."""
    __tablename__ = 'game_groups'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False)


class GameGroupMember(db.Model):
    """A game in a group, at its place in the order. A game is in one group at most."""
    __tablename__ = 'game_group_members'

    game_id = db.Column(db.Integer, db.ForeignKey('video_games.id', ondelete='CASCADE'), primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey('game_groups.id', ondelete='CASCADE'), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)

    group = db.relationship('GameGroup', backref=db.backref(
        'members', lazy=True, cascade='all, delete-orphan', order_by='GameGroupMember.position'))
    game = db.relationship('VideoGame', backref=db.backref('group_member', uselist=False, lazy=True,
                                                            cascade='all, delete-orphan'))


class Watch(db.Model):
    """One viewing: a movie, or one episode of a show. Rewatches get their own
    row. viewer is a name from the viewers list (kept in the database, not the
    code); watched_at is UTC, or empty when we don't know when."""
    __tablename__ = 'watches'

    id = db.Column(db.Integer, primary_key=True)
    title_id = db.Column(db.Integer, db.ForeignKey('titles.id', ondelete='CASCADE'), nullable=False, index=True)
    viewer = db.Column(db.String(40), nullable=True, index=True)
    season = db.Column(db.Integer, nullable=True)        # TV only
    episode = db.Column(db.Integer, nullable=True)       # TV only
    watched_at = db.Column(db.DateTime, nullable=True, index=True)
    source = db.Column(db.String(10), nullable=False, default='manual')     # 'manual' or 'trakt'
    trakt_id = db.Column(db.BigInteger, nullable=True, unique=True)         # Trakt history id
    created_at = db.Column(db.DateTime, nullable=False)

    title = db.relationship('Title', backref=db.backref('watches', lazy=True, passive_deletes=True))


class WatchlistEntry(db.Model):
    """Something someone wants to watch."""
    __tablename__ = 'watchlist'
    __table_args__ = (db.UniqueConstraint('title_id', 'viewer'),)

    id = db.Column(db.Integer, primary_key=True)
    title_id = db.Column(db.Integer, db.ForeignKey('titles.id', ondelete='CASCADE'), nullable=False, index=True)
    viewer = db.Column(db.String(40), nullable=True)
    added_at = db.Column(db.DateTime, nullable=False)

    title = db.relationship('Title', backref=db.backref('watchlist_entries', lazy=True, passive_deletes=True))


class TvSeason(db.Model):
    """A season of a show, from TMDB, for progress: how many episodes have aired."""
    __tablename__ = 'tv_seasons'

    title_id = db.Column(db.Integer, db.ForeignKey('titles.id', ondelete='CASCADE'), primary_key=True)
    season = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=True)
    episode_count = db.Column(db.Integer, nullable=False, default=0)    # aired so far
    air_date = db.Column(db.Date, nullable=True)

    title = db.relationship('Title', backref=db.backref(
        'tv_seasons', lazy=True, passive_deletes=True, cascade='all, delete-orphan',
        order_by='TvSeason.season'))



class BookZone(db.Model):
    """A piece of furniture that holds one kind of book. `name` is the
    category the public site shows (Fiction); `place` is where it is in the
    house, for us only (Main floor Kallax). Kept in the database, not the code."""
    __tablename__ = 'book_zones'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    place = db.Column(db.String(200), nullable=True)
    capacity = db.Column(db.Integer, nullable=True)          # books it holds, roughly
    suggest = db.Column(db.String(20), nullable=True)        # 'mass_market' or 'oversize': new books that size go here
    position = db.Column(db.Integer, nullable=False, default=0)
