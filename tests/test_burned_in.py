import numpy as np
import pydicom
import pytest
from PIL import Image

from deid import burned_in
from deid.burned_in import ocr_boxes, redact_dicom_pixels, redact_raster
from deid.synthetic import render_text_image

pytestmark = pytest.mark.skipif(
    burned_in.pytesseract is None, reason="pytesseract not installed"
)


def _words(arr):
    return {b.text.upper() for b in ocr_boxes(arr, min_conf=30)}


def test_ocr_finds_burned_in_name_before_redaction():
    arr = render_text_image(["TESTPATIENT ALPHA", "ID SYN0001"])
    words = _words(arr)
    assert any("TESTPATIENT" in w or "ALPHA" in w for w in words), words


def test_all_mode_removes_every_detected_word(raw_dicom):
    ds = pydicom.dcmread(raw_dicom)
    before = ds.pixel_array.copy()
    painted = redact_dicom_pixels(ds, mode="all")
    after = ds.pixel_array

    assert painted > 0
    assert after.shape == before.shape and after.dtype == before.dtype
    assert not (before == after).all()
    assert not any("TESTPATIENT" in w or "SYN0001" in w for w in _words(after))


def test_pattern_mode_masks_identifier_like_words_only():
    arr = render_text_image(["TESTPATIENT ALPHA", "MRN 88421377"])
    redacted, boxes = burned_in.redact_frame(arr, mode="pattern")
    kept_texts = {b.text for b in ocr_boxes(redacted)}
    assert "88421377" not in kept_texts
    assert boxes, "pattern mode should paint at least the digit run"


def test_off_mode_leaves_pixels_unchanged(raw_dicom):
    ds = pydicom.dcmread(raw_dicom)
    before = ds.PixelData
    assert redact_dicom_pixels(ds, mode="off") == 0
    assert ds.PixelData == before


def test_compressed_transfer_syntax_is_refused(raw_dicom):
    from pydicom.uid import JPEGBaseline8Bit

    ds = pydicom.dcmread(raw_dicom)
    ds.file_meta.TransferSyntaxUID = JPEGBaseline8Bit
    with pytest.raises(ValueError, match="compressed"):
        redact_dicom_pixels(ds, mode="all")


def test_raster_redaction_removes_text():
    img = Image.fromarray(render_text_image(["TESTPATIENT ALPHA"]))
    out, painted = redact_raster(img, mode="all")
    assert painted > 0
    assert not any("TESTPATIENT" in w for w in _words(np.asarray(out)))
