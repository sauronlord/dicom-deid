import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from deid.image_metadata import save_clean, strip_metadata
from deid.synthetic import make_png


def test_png_text_chunks_are_removed(tmp_path):
    src = make_png(tmp_path / "in.png", ["TESTPATIENT ALPHA"])
    img = Image.open(src)
    assert "Patient" in img.info

    clean, removed = strip_metadata(img)
    assert "Patient" in removed
    assert "Patient" not in clean.info

    out = tmp_path / "out.png"
    save_clean(clean, out)
    assert "Patient" not in Image.open(out).info


def test_pixels_are_unchanged_by_metadata_stripping(tmp_path):
    arr = np.arange(64 * 64, dtype=np.uint8).reshape(64, 64)
    info = PngInfo()
    info.add_text("Comment", "PATIENT NAME HERE")
    src = tmp_path / "in.png"
    Image.fromarray(arr).save(src, pnginfo=info)

    clean, _ = strip_metadata(Image.open(src))
    assert np.array_equal(np.asarray(clean), arr)
