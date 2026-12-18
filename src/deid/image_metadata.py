"""Metadata stripping for ordinary raster images (PNG, JPEG, TIFF, ...).

Screenshots and exported images can carry text chunks, EXIF blocks and XMP
packets that name patients or devices. This module rebuilds each image from
its pixel values alone, so none of the original container metadata survives.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image


def strip_metadata(img: Image.Image) -> tuple[Image.Image, list[str]]:
    """Return a copy of ``img`` with no metadata and the names of the keys removed."""
    removed = sorted(str(k) for k in img.info.keys())
    if len(img.getexif()) > 0:
        removed.append("EXIF")
    clean = Image.fromarray(np.asarray(img).copy())
    return clean, removed


def save_clean(img: Image.Image, dst: Path) -> None:
    """Save ``img`` without carrying over metadata, keeping the format from the suffix."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst)
