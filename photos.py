"""Photos for the bar TV screensaver.

Uploads come from the phone remote. Each is turned upright, shrunk to TV size and
saved as JPEG in the database, with a small thumbnail for the remote. They live
in Postgres rather than the repo because the repo is public, and rather than on
disk because Railway's disk is wiped on every deploy.
"""
import io
import random
from datetime import datetime, timezone

from PIL import Image, ImageOps

try:  # iPhone photos arrive as HEIC
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

from models import db, ScreensaverPhoto, DisplaySetting

TV_SIZE = 2560      # longest edge, px: sharp on a 1440p screen, fine on 4K
THUMB_SIZE = 240
MAX_PIXELS = 80_000_000   # refuse absurd images before decoding them

# Share of screensaver slots that show a photo, when photos are on
PHOTO_SHARE = 0.2


class PhotoError(ValueError):
    pass


def _jpeg(img, quality):
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=quality, optimize=True, progressive=True)
    return buf.getvalue()


def process(stream):
    """Uploaded file -> (tv_jpeg, thumb_jpeg, width, height)."""
    try:
        img = Image.open(stream)
        if img.width * img.height > MAX_PIXELS:
            raise PhotoError('That image is too big')
        img = ImageOps.exif_transpose(img)   # phones store rotation as a tag
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGBA')
            flat = Image.new('RGB', img.size, (0, 0, 0))
            flat.paste(img, mask=img.split()[-1])
            img = flat
        img = img.convert('RGB')
    except PhotoError:
        raise
    except Exception:
        raise PhotoError("That doesn't look like a photo")

    tv = img.copy()
    tv.thumbnail((TV_SIZE, TV_SIZE), Image.LANCZOS)
    thumb = ImageOps.fit(img, (THUMB_SIZE, THUMB_SIZE), Image.LANCZOS)
    return _jpeg(tv, 85), _jpeg(thumb, 80), tv.width, tv.height


def add_photo(stream):
    image, thumb, width, height = process(stream)
    photo = ScreensaverPhoto(image=image, thumb=thumb, width=width, height=height,
                             active=True, created_at=datetime.now(timezone.utc).replace(tzinfo=None))
    db.session.add(photo)
    db.session.commit()
    return photo


def photos_enabled():
    setting = db.session.get(DisplaySetting, 'photos_enabled')
    return setting is None or setting.value == '1'   # on unless switched off


def set_photos_enabled(enabled):
    setting = db.session.get(DisplaySetting, 'photos_enabled')
    if setting is None:
        setting = DisplaySetting(key='photos_enabled')
        db.session.add(setting)
    setting.value = '1' if enabled else '0'
    db.session.commit()


def photo_dict(photo):
    return {'id': photo.id, 'active': photo.active,
            'thumb_url': f'/admin/photos/{photo.id}/thumb.jpg'}


def photos_state():
    photos = ScreensaverPhoto.query.order_by(ScreensaverPhoto.id.desc()).all()
    return {'enabled': photos_enabled(), 'photos': [photo_dict(p) for p in photos]}


def random_photo():
    if not photos_enabled():
        return None
    return (ScreensaverPhoto.query.filter_by(active=True)
            .order_by(db.func.random()).first())


def photo_payload(photo):
    url = f'/photos/{photo.id}.jpg'
    return {'kind': 'photo', 'id': photo.id, 'cover_image_url': url,
            'width': photo.width, 'height': photo.height}
