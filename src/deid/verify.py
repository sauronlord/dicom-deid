"""Independent verifier: checks scrubbed output for remaining identifiers.

This module deliberately does NOT import ``dicom_scrub`` or ``burned_in``. It
has its own keyword list, its own identifier patterns and its own OCR call,
so a bug in the scrubber is unlikely to be mirrored here. It is the only
thing that decides whether a batch passes.

Reports never contain identifier values. Findings name the tag or the OCR box
and the rule that fired, so reports can be shared and stored.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pydicom
from PIL import Image
from pydicom.multival import MultiValue

try:
    import pytesseract
    from pytesseract import Output
except ImportError:  # pragma: no cover
    pytesseract = None
    Output = None

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
DICOM_SUFFIXES = {".dcm", ".dicom"}

# The verifier's own list. Intentionally independent of the scrubber's list.
IDENTIFIER_KEYWORDS = frozenset(
    {
        "PatientName",
        "PatientID",
        "PatientBirthDate",
        "PatientAddress",
        "OtherPatientIDs",
        "OtherPatientNames",
        "ReferringPhysicianName",
        "PerformingPhysicianName",
        "OperatorsName",
        "InstitutionName",
        "InstitutionAddress",
        "StationName",
        "AccessionNumber",
        "ImageComments",
        "PatientComments",
        "AdditionalPatientHistory",
    }
)
DATE_KEYWORDS = frozenset({"StudyDate", "SeriesDate", "AcquisitionDate", "ContentDate", "PatientBirthDate"})
TIME_KEYWORDS = frozenset({"StudyTime", "SeriesTime", "AcquisitionTime", "ContentTime"})
UID_KEYWORDS = frozenset({"StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID"})

YEAR_ONLY = re.compile(r"^\d{4}0101$")
# Identifier-like words on the burned-in layer.
_PATTERNS = {
    "long_number": re.compile(r"\d{4,}"),
    "date_like": re.compile(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}"),
    "person_caret": re.compile(r"[A-Za-z]+\^[A-Za-z]+"),
    "upper_code": re.compile(r"^[A-Z]{3,}\d*$"),
}
OCR_MIN_CONF = 30.0


@dataclass
class Finding:
    check: str
    rule: str
    where: str


@dataclass
class FileReport:
    file: str
    kind: str
    findings: list[Finding] = field(default_factory=list)
    ocr_words_seen: int = 0

    @property
    def passed(self) -> bool:
        return not self.findings

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "kind": self.kind,
            "passed": self.passed,
            "ocr_words_seen": self.ocr_words_seen,
            "findings": [asdict(f) for f in self.findings],
        }


def _string_values(ds: pydicom.Dataset):
    """Yield (tag, keyword, text) for every non-binary element, recursing into sequences."""
    for elem in ds:
        keyword = elem.keyword or "Private"
        tag = f"({elem.tag.group:04X},{elem.tag.element:04X})"
        if elem.VR == "SQ":
            for item in elem.value:
                yield from _string_values(item)
            continue
        value = elem.value
        if value is None or isinstance(value, bytes):
            continue
        if isinstance(value, MultiValue):
            text = " ".join(str(v) for v in value)
        else:
            text = str(value)
        if text.strip():
            yield tag, keyword, text


def _contains_token(token: str, text: str) -> bool:
    """Whole-word match, so short tokens do not fire inside unrelated words."""
    return re.search(r"(?<![A-Z0-9])" + re.escape(token) + r"(?![A-Z0-9])", text) is not None


def _identifier_tokens(original_values, known: list[str]) -> set[str]:
    """Collect tokens from original identifier values that must not reappear.

    Dates are skipped here: they are handled by the year-only rule.
    """
    tokens: set[str] = set()
    for _tag, keyword, text in original_values:
        if keyword in IDENTIFIER_KEYWORDS and keyword not in DATE_KEYWORDS:
            for part in re.split(r"[\^\s,;/]+", text):
                if len(part) >= 4 and not YEAR_ONLY.match(part):
                    tokens.add(part.upper())
    for k in known:
        for part in re.split(r"[\^\s,;/]+", k):
            if len(part) >= 3:
                tokens.add(part.upper())
    return tokens


def _token_leaks(ds: pydicom.Dataset, tokens: set[str], check: str, rule: str) -> list[Finding]:
    """Flag each token that appears as a whole word in any output string value."""
    out_texts = [text.upper() for _t, _k, text in _string_values(ds)]
    hits = []
    for token in sorted(tokens):
        if any(_contains_token(token, text) for text in out_texts):
            hits.append(Finding(check, rule, "any string value"))
    return hits


def check_header(
    out_ds: pydicom.Dataset,
    original_ds: pydicom.Dataset | None,
    known: list[str],
) -> list[Finding]:
    findings: list[Finding] = []

    for elem in out_ds:
        if elem.tag.is_private:
            findings.append(Finding("header", "private_tag_present", f"({elem.tag.group:04X},{elem.tag.element:04X})"))

    for tag, keyword, text in _string_values(out_ds):
        if keyword in IDENTIFIER_KEYWORDS and keyword not in DATE_KEYWORDS:
            findings.append(Finding("header", "identifier_keyword_not_blank", tag))
        if keyword in DATE_KEYWORDS and text.strip() and not YEAR_ONLY.match(text.strip()):
            findings.append(Finding("header", "date_not_year_only", tag))
        if keyword in TIME_KEYWORDS and text.strip():
            findings.append(Finding("header", "time_not_removed", tag))

    if original_ds is not None:
        original_values = list(_string_values(original_ds))
        out_uids = {str(e.value) for e in out_ds.iterall() if e.keyword in UID_KEYWORDS and e.value}
        orig_uids = {
            str(e.value) for e in original_ds.iterall() if e.keyword in UID_KEYWORDS and e.value
        }
        if out_uids & orig_uids:
            findings.append(Finding("header", "original_uid_retained", "UID"))

        tokens = _identifier_tokens(original_values, known)
        findings += _token_leaks(out_ds, tokens, "header", "original_identifier_token_present")
    elif known:
        findings += _token_leaks(out_ds, _identifier_tokens([], known), "header", "known_identifier_present")

    return findings


def _gray_u8(arr: np.ndarray) -> np.ndarray:
    if arr.dtype != np.uint8:
        lo, hi = float(arr.min()), float(arr.max())
        if hi <= lo:
            return np.zeros(arr.shape, dtype=np.uint8)
        arr = ((arr.astype(np.float64) - lo) / (hi - lo) * 255).astype(np.uint8)
    return arr


def ocr_words(arr: np.ndarray) -> list[tuple[str, float]]:
    if pytesseract is None:
        raise RuntimeError("pytesseract is required for the burned-in text check")
    image = Image.fromarray(_gray_u8(arr))
    if image.mode != "L":
        image = image.convert("L")
    data = pytesseract.image_to_data(image, output_type=Output.DICT, config="--psm 11")
    words = []
    for text, conf in zip(data["text"], data["conf"]):
        text = (text or "").strip()
        try:
            c = float(conf)
        except (TypeError, ValueError):
            continue
        if text and c >= OCR_MIN_CONF:
            words.append((text, c))
    return words


def check_pixels(frames: list[np.ndarray], original_tokens: set[str]) -> tuple[list[Finding], int]:
    findings: list[Finding] = []
    seen = 0
    for index, frame in enumerate(frames):
        for word, _conf in ocr_words(frame):
            seen += 1
            where = f"frame {index}"
            for rule, pattern in _PATTERNS.items():
                if pattern.search(word):
                    findings.append(Finding("pixels", f"burned_in_{rule}", where))
                    break
            else:
                if word.upper() in original_tokens:
                    findings.append(Finding("pixels", "burned_in_known_identifier", where))
    return findings, seen


def verify_dicom(
    path: Path,
    original: Path | None = None,
    known: list[str] | None = None,
    check_pixels_enabled: bool = True,
) -> FileReport:
    known = known or []
    report = FileReport(file=path.name, kind="dicom")
    out_ds = pydicom.dcmread(path)
    original_ds = pydicom.dcmread(original) if original else None

    report.findings += check_header(out_ds, original_ds, known)

    if check_pixels_enabled and "PixelData" in out_ds:
        tokens = _identifier_tokens(
            list(_string_values(original_ds)) if original_ds is not None else [], known
        )
        arr = out_ds.pixel_array
        frames_total = int(getattr(out_ds, "NumberOfFrames", 1) or 1)
        frames = list(arr) if frames_total > 1 else [arr]
        pix_findings, seen = check_pixels(frames, tokens)
        report.findings += pix_findings
        report.ocr_words_seen = seen
    return report


def verify_raster(
    path: Path,
    original: Path | None = None,
    known: list[str] | None = None,
    check_pixels_enabled: bool = True,
) -> FileReport:
    known = known or []
    report = FileReport(file=path.name, kind="raster")
    img = Image.open(path)

    for key, value in img.info.items():
        if isinstance(value, str) and value.strip():
            report.findings.append(Finding("metadata", "text_chunk_present", str(key)[:32]))
    if len(img.getexif()) > 0:
        report.findings.append(Finding("metadata", "exif_present", "EXIF"))

    if check_pixels_enabled:
        original_values = []
        if original is not None:
            for key, value in Image.open(original).info.items():
                if isinstance(value, str):
                    original_values.append(("", "ImageComments", value))
        tokens = _identifier_tokens(original_values, known)
        pix_findings, seen = check_pixels([np.asarray(img)], tokens)
        report.findings += pix_findings
        report.ocr_words_seen = seen
    return report


def verify_tree(
    out_dir: Path,
    original_dir: Path | None = None,
    known: list[str] | None = None,
    check_pixels_enabled: bool = True,
) -> list[FileReport]:
    reports: list[FileReport] = []
    for path in sorted(p for p in out_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(out_dir)
        original = (original_dir / rel) if original_dir else None
        if original is not None and not original.exists():
            original = None
        suffix = path.suffix.lower()
        if suffix in DICOM_SUFFIXES:
            reports.append(verify_dicom(path, original, known, check_pixels_enabled))
        elif suffix in IMAGE_SUFFIXES:
            reports.append(verify_raster(path, original, known, check_pixels_enabled))
    return reports
