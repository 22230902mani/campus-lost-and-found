"""Pillow image processing: resize and strip all EXIF/GPS metadata before saving."""
import uuid
from io import BytesIO
from PIL import Image, ImageOps
from django.core.files.base import ContentFile


def strip_exif_and_resize(uploaded_file, max_size=(1200, 1200), prefix='item') -> ContentFile:
    """
    Open an uploaded image, apply EXIF orientation to pixels, copy into a fresh
    Image canvas with zero metadata/EXIF/GPS/XMP, resize within max_size, and
    return a clean JPEG ContentFile.
    """
    uploaded_file.seek(0)
    with Image.open(uploaded_file) as src:
        oriented = ImageOps.exif_transpose(src)
        if oriented.mode not in ('RGB', 'L'):
            oriented = oriented.convert('RGB')
        elif oriented.mode == 'L':
            oriented = oriented.convert('RGB')

        # Copy pixel data into a brand-new Image so src.info (exif, gps, icc) is completely dropped
        clean = Image.new('RGB', oriented.size)
        clean.paste(oriented)
        clean.thumbnail(max_size, Image.Resampling.LANCZOS)

        buf = BytesIO()
        clean.save(buf, format='JPEG', quality=85, optimize=True)
        buf.seek(0)
        filename = f"{prefix}_{uuid.uuid4().hex[:12]}.jpg"
        return ContentFile(buf.getvalue(), name=filename)
