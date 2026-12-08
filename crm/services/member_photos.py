"""Validated profile images, independent of biometric enrollment."""
import logging
import uuid
import warnings
from io import BytesIO

from django.core.exceptions import ValidationError
from PIL import Image, ImageOps, UnidentifiedImageError

from crm.aws_utils import get_bucket_name, get_s3_client

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 25_000_000
logger = logging.getLogger(__name__)


def prepare_photo(upload):
    if upload.size > MAX_BYTES:
        raise ValidationError('This photo is too large. Choose an image of 5 MB or less.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            upload.seek(0)
            with Image.open(upload) as image:
                if image.format not in {'JPEG', 'PNG', 'WEBP'}:
                    raise ValidationError('Choose a JPEG, PNG, or WebP image.')
                if image.width * image.height > MAX_PIXELS:
                    raise ValidationError('This image has too many pixels. Choose an image under 25 megapixels.')
                if getattr(image, 'is_animated', False):
                    raise ValidationError('Animated images are not supported. Choose a still photo.')
                image.verify()
            upload.seek(0)
            with Image.open(upload) as image:
                image.load()
                image = ImageOps.exif_transpose(image)
                image.thumbnail((1200, 1200))
                rgba = image.convert('RGBA')
                clean = Image.new('RGB', rgba.size, 'white')
                clean.paste(rgba, mask=rgba.getchannel('A'))
                output = BytesIO()
                clean.save(output, format='JPEG', quality=88)
                return output.getvalue()
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValidationError('This file is not a valid image or is damaged. Choose another JPEG, PNG, or WebP photo.') from exc


def store_photo(data):
    key = f'member-photos/{uuid.uuid4().hex}.jpg'
    get_s3_client().put_object(Bucket=get_bucket_name(), Key=key, Body=data,
                              ContentType='image/jpeg', ServerSideEncryption='AES256')
    return key


def delete_replaced_photo(key):
    if key and key.startswith('member-photos/'):
        try:
            get_s3_client().delete_object(Bucket=get_bucket_name(), Key=key)
        except Exception:
            logger.warning('Could not clean up a replaced member photo.', exc_info=True)
