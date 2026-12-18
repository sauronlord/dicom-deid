"""Burned-in text redaction for pixel data.

Patient labels are often drawn directly into the image (ultrasound screens,
screenshots, secondary-capture exports). This module finds text with
Tesseract OCR and paints over the word boxes.

Modes
-----
``all``      mask every word the OCR engine reports above the confidence
             threshold. This is the default because OCR misses text, so the
             safe failure is masking something that was not an identifier.
``pattern``  mask only words that look like identifiers (long digit runs,
             caret-separated person names, upper-case codes, dates). Keeps
             more image content but can miss identifiers the patterns do not
             anticipate. The verifier checks this mode independently.
``off``      do not touch pixels.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pydicom
from PIL import Image

try:  # OCR is optional at import time so header-only work still runs.
    import pytesseract
    from pytesseract import Output
except ImportError:  # pragma: no cover
    pytesseract = None
    Output = None

MODES = ("all", "pattern", "off")
DEFAULT_MIN_CONF = 30.0
PAD_PX = 3
# Tesseract's sparse-text page segmentation suits scattered overlay labels.
OCR_CONFIG = "--psm 11"

_DIGIT_RUN = re.compile(r"\d{4,}")
_DATE_LIKE = re.compile(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}")


@dataclass(frozen=True)
class TextBox:
    left: int
    top: int
    width: int
    height: int
    text: str
    conf: float


def _to_uint8(arr: np.ndarray) -> np.ndarray:
    """Scale an array to 0..255 so OCR sees a consistent contrast range."""
    if arr.dtype == np.uint8:
        return arr
    lo = float(arr.min())
    hi = float(arr.max())
    if hi <= lo:
        return np.zeros(arr.shape, dtype=np.uint8)
    scaled = (arr.astype(np.float64) - lo) / (hi - lo) * 255.0
    return scaled.astype(np.uint8)


def _as_gray_image(arr: np.ndarray) -> Image.Image:
    if arr.ndim == 3 and arr.shape[-1] == 3:
        return Image.fromarray(_to_uint8(arr)).convert("L")
    return Image.fromarray(_to_uint8(arr))


def ocr_boxes(arr: np.ndarray, min_conf: float = DEFAULT_MIN_CONF) -> list[TextBox]:
    """Return word boxes the OCR engine finds in a single frame."""
    if pytesseract is None:
        raise RuntimeError("pytesseract is not installed; install it to use burned-in redaction")
    image = _as_gray_image(arr)
    data = pytesseract.image_to_data(image, output_type=Output.DICT, config=OCR_CONFIG)
    boxes: list[TextBox] = []
    for i, text in enumerate(data["text"]):
        text = (text or "").strip()
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            continue
        if not text or conf < min_conf:
            continue
        boxes.append(
            TextBox(
                left=int(data["left"][i]),
                top=int(data["top"][i]),
                width=int(data["width"][i]),
                height=int(data["height"][i]),
                text=text,
                conf=conf,
            )
        )
    return boxes


def looks_like_identifier(word: str) -> bool:
    """Heuristic used by ``pattern`` mode."""
    if _DIGIT_RUN.search(word) or _DATE_LIKE.search(word):
        return True
    if "^" in word:
        return True
    letters = re.sub(r"[^A-Za-z]", "", word)
    return len(letters) >= 2 and letters.isupper()


def select_boxes(boxes: list[TextBox], mode: str) -> list[TextBox]:
    if mode == "all":
        return boxes
    if mode == "pattern":
        return [b for b in boxes if looks_like_identifier(b.text)]
    raise ValueError(f"unknown burn-in mode for selection: {mode}")


def paint_boxes(arr: np.ndarray, boxes: list[TextBox], fill: float) -> np.ndarray:
    """Return a copy of ``arr`` with each box (plus padding) set to ``fill``."""
    out = arr.copy()
    h, w = out.shape[:2]
    for b in boxes:
        x0 = max(b.left - PAD_PX, 0)
        y0 = max(b.top - PAD_PX, 0)
        x1 = min(b.left + b.width + PAD_PX, w)
        y1 = min(b.top + b.height + PAD_PX, h)
        out[y0:y1, x0:x1] = fill
    return out


def _background_value(arr: np.ndarray, photometric: str) -> float:
    """Pick a fill value that reads as background for the photometric type."""
    if photometric == "MONOCHROME1":
        return float(arr.max())
    if photometric == "MONOCHROME2":
        return float(arr.min())
    return 0.0


MAX_PASSES = 3


def redact_frame(
    arr: np.ndarray,
    mode: str = "all",
    min_conf: float = DEFAULT_MIN_CONF,
    fill: float = 0.0,
    max_passes: int = MAX_PASSES,
) -> tuple[np.ndarray, list[TextBox]]:
    """Redact one frame and return the redacted copy with the boxes that were painted.

    OCR misses text. Masking one word can also expose a neighbour that the
    first pass did not read cleanly, so detection repeats on the painted
    frame until a pass finds nothing new, up to ``max_passes``.
    """
    if mode == "off":
        return arr, []
    current = arr
    painted: list[TextBox] = []
    for _ in range(max_passes):
        boxes = select_boxes(ocr_boxes(current, min_conf), mode)
        if not boxes:
            break
        current = paint_boxes(current, boxes, fill)
        painted.extend(boxes)
    return current, painted


def redact_dicom_pixels(
    ds: pydicom.Dataset, mode: str = "all", min_conf: float = DEFAULT_MIN_CONF
) -> int:
    """Redact burned-in text in a DICOM dataset's pixel data.

    Returns the number of boxes painted across all frames. Compressed transfer
    syntaxes are refused: decompress them first so that the painted pixels are
    what gets stored.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if mode == "off" or "PixelData" not in ds:
        return 0
    if ds.file_meta.TransferSyntaxUID.is_compressed:
        raise ValueError(
            "compressed transfer syntax; decompress before redaction "
            f"({ds.file_meta.TransferSyntaxUID})"
        )

    arr = ds.pixel_array
    dtype = arr.dtype.newbyteorder("<")
    frames_total = int(getattr(ds, "NumberOfFrames", 1) or 1)
    frames = arr if frames_total > 1 else arr[np.newaxis, ...]

    photometric = str(getattr(ds, "PhotometricInterpretation", "MONOCHROME2"))
    fill = _background_value(frames, photometric)

    painted = 0
    redacted = []
    for frame in frames:
        out, boxes = redact_frame(frame, mode, min_conf, fill)
        redacted.append(out)
        painted += len(boxes)

    result = np.stack(redacted).astype(dtype, copy=False)
    if frames_total <= 1:
        result = result[0]
    ds.PixelData = np.ascontiguousarray(result).tobytes()
    return painted


def redact_raster(
    img: Image.Image, mode: str = "all", min_conf: float = DEFAULT_MIN_CONF
) -> tuple[Image.Image, int]:
    """Redact text in an ordinary raster image (PNG, JPEG, TIFF...)."""
    if mode == "off":
        return img, 0
    arr = np.asarray(img)
    fill = 0.0
    redacted, boxes = redact_frame(arr, mode, min_conf, fill)
    return Image.fromarray(redacted.astype(arr.dtype)), len(boxes)
