import ast
from pathlib import Path

import pydicom
import pytest

from deid import burned_in
from deid import verify as verifier
from deid.burned_in import redact_dicom_pixels
from deid.dicom_scrub import UIDMapper, scrub_file

needs_ocr = pytest.mark.skipif(verifier.pytesseract is None, reason="pytesseract not installed")


def _scrubbed(raw: Path, tmp_path: Path, pixels: bool = True) -> Path:
    out = tmp_path / "scrubbed.dcm"
    scrub_file(raw, out, UIDMapper(key=b"k" * 32))
    if pixels:
        ds = pydicom.dcmread(out)
        redact_dicom_pixels(ds, mode="all")
        ds.save_as(out, enforce_file_format=True)
    return out


def test_verifier_does_not_import_the_scrubbing_code():
    """Independence: the checker must not share code with the thing it checks."""
    source = Path(verifier.__file__).read_text()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert "deid.dicom_scrub" not in imported
    assert "deid.burned_in" not in imported


def test_raw_file_fails_header_checks(raw_dicom):
    report = verifier.verify_dicom(raw_dicom, check_pixels_enabled=False)
    rules = {f.rule for f in report.findings}
    assert not report.passed
    assert "identifier_keyword_not_blank" in rules
    assert "private_tag_present" in rules
    assert "date_not_year_only" in rules


@needs_ocr
def test_raw_file_fails_burned_in_check(raw_dicom):
    report = verifier.verify_dicom(raw_dicom)
    assert any(f.check == "pixels" for f in report.findings)


@needs_ocr
def test_fully_scrubbed_file_passes(raw_dicom, tmp_path):
    scrubbed = _scrubbed(raw_dicom, tmp_path)
    report = verifier.verify_dicom(scrubbed, original=raw_dicom, known=["TESTPATIENT", "ALPHA"])
    assert report.passed, [f.rule for f in report.findings]


@needs_ocr
def test_header_only_scrub_is_caught_by_pixel_check(raw_dicom, tmp_path):
    scrubbed = _scrubbed(raw_dicom, tmp_path, pixels=False)
    report = verifier.verify_dicom(scrubbed, original=raw_dicom, known=["TESTPATIENT", "ALPHA"])
    assert not report.passed
    assert any(f.check == "pixels" for f in report.findings)


def test_retained_original_uid_is_caught(raw_dicom, tmp_path):
    unscrubbed_copy = tmp_path / "copy.dcm"
    unscrubbed_copy.write_bytes(raw_dicom.read_bytes())
    report = verifier.verify_dicom(unscrubbed_copy, original=raw_dicom, check_pixels_enabled=False)
    assert "original_uid_retained" in {f.rule for f in report.findings}


def test_findings_never_contain_identifier_values(raw_dicom):
    report = verifier.verify_dicom(raw_dicom, original=raw_dicom, check_pixels_enabled=False)
    text = str(report.to_dict())
    assert "TESTPATIENT" not in text
    assert "SYN0001" not in text
