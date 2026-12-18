"""Header-level de-identification for DICOM datasets.

The rules follow the spirit of DICOM PS3.15 Annex E (Basic Application Level
Confidentiality Profile): direct identifiers are blanked, dates keep only the
year, private vendor tags are removed, and UIDs are remapped so that studies
and series still link together after scrubbing.

Design notes
------------
* UIDs are remapped with HMAC-SHA256 under a key. The same key gives the same
  mapping across runs (so a batch can be re-scrubbed consistently), and no
  mapping table has to be stored. Without the key the mapping cannot be
  reproduced, so the original UIDs cannot be recovered from the output.
* Action records name the tag and the action taken. They never contain the
  original value, so the audit log does not reintroduce identifiers.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Iterator

import pydicom
from pydicom.dataset import Dataset

DEIDENTIFICATION_METHOD = "dicom-deid 0.1.0 (basic profile, prototype)"

# Keywords whose values are blanked. Chosen to cover the direct identifiers in
# PS3.15 Annex E plus free-text fields that often contain names.
BLANK_KEYWORDS = frozenset(
    {
        "PatientName",
        "PatientID",
        "PatientBirthTime",
        "PatientAddress",
        "PatientTelephoneNumbers",
        "OtherPatientIDs",
        "OtherPatientNames",
        "OtherPatientIDsSequence",
        "PatientMotherBirthName",
        "MilitaryRank",
        "BranchOfService",
        "ReferringPhysicianName",
        "ReferringPhysicianAddress",
        "ReferringPhysicianTelephoneNumbers",
        "PerformingPhysicianName",
        "NameOfPhysiciansReadingStudy",
        "OperatorsName",
        "RequestingPhysician",
        "ScheduledPerformingPhysicianName",
        "InstitutionName",
        "InstitutionAddress",
        "InstitutionalDepartmentName",
        "StationName",
        "AccessionNumber",
        "StudyID",
        "DeviceSerialNumber",
        "AdditionalPatientHistory",
        "PatientComments",
        "ImageComments",
        "RequestAttributesSequence",
    }
)

# Date keywords: keep the year, set month and day to January 1st. Dates are
# identifiers under Safe Harbor, but the year is usually needed for research.
DATE_KEYWORDS = frozenset(
    {
        "PatientBirthDate",
        "StudyDate",
        "SeriesDate",
        "AcquisitionDate",
        "ContentDate",
        "InstanceCreationDate",
        "AcquisitionDateTime",
        "StudyDateTime",
        "SeriesDateTime",
    }
)

# Time keywords: removed entirely (times combined with dates identify episodes).
TIME_KEYWORDS = frozenset(
    {"StudyTime", "SeriesTime", "AcquisitionTime", "ContentTime", "InstanceCreationTime"}
)

# UIDs that identify instances and studies and are remapped. Class and transfer
# syntax UIDs are standard values and are left alone.
REMAP_UID_KEYWORDS = frozenset(
    {
        "StudyInstanceUID",
        "SeriesInstanceUID",
        "SOPInstanceUID",
        "FrameOfReferenceUID",
        "SynchronizationFrameOfReferenceUID",
        "ReferencedSOPInstanceUID",
        "MediaStorageSOPInstanceUID",
    }
)


class UIDMapper:
    """Deterministic, keyed remapping of UIDs."""

    def __init__(self, key: bytes | None = None):
        self.key_is_random = key is None
        self._key = key if key is not None else secrets.token_bytes(32)
        self._cache: dict[str, str] = {}

    def map(self, uid: str) -> str:
        if uid not in self._cache:
            digest = hmac.new(self._key, uid.encode("ascii"), hashlib.sha256).digest()
            # "2.25." followed by a decimal integer is a valid UUID-derived UID
            # and fits within the 64-character DICOM limit.
            self._cache[uid] = "2.25." + str(int.from_bytes(digest[:16], "big"))
        return self._cache[uid]


@dataclass(frozen=True)
class ScrubAction:
    """One change made to a header element. Holds no original value."""

    tag: str
    keyword: str
    action: str
    level: int  # nesting depth; 0 is the top-level dataset


def _iter_datasets(ds: Dataset, depth: int = 0) -> Iterator[tuple[Dataset, int]]:
    yield ds, depth
    for elem in ds:
        if elem.VR == "SQ":
            for item in elem.value:
                yield from _iter_datasets(item, depth + 1)


def _scrub_date(value: str) -> str:
    text = str(value).strip()
    if len(text) >= 4 and text[:4].isdigit():
        return text[:4] + "0101"
    return ""


def scrub_dataset(
    ds: Dataset, mapper: UIDMapper, keep_private: bool = False
) -> list[ScrubAction]:
    """Scrub a DICOM dataset in place and return the list of actions taken."""
    actions: list[ScrubAction] = []

    for dataset, depth in _iter_datasets(ds):
        for elem in list(dataset):
            keyword = elem.keyword or ""
            tag = f"({elem.tag.group:04X},{elem.tag.element:04X})"

            if elem.tag.is_private and not keep_private:
                del dataset[elem.tag]
                actions.append(ScrubAction(tag, keyword or "Private", "removed_private", depth))
                continue

            if keyword in BLANK_KEYWORDS:
                if elem.VR == "SQ":
                    del dataset[elem.tag]
                    actions.append(ScrubAction(tag, keyword, "removed_sequence", depth))
                else:
                    elem.value = ""
                    actions.append(ScrubAction(tag, keyword, "blanked", depth))
            elif keyword in DATE_KEYWORDS:
                elem.value = _scrub_date(elem.value)
                actions.append(ScrubAction(tag, keyword, "date_to_year", depth))
            elif keyword in TIME_KEYWORDS:
                elem.value = ""
                actions.append(ScrubAction(tag, keyword, "blanked", depth))
            elif keyword in REMAP_UID_KEYWORDS and elem.value:
                elem.value = mapper.map(str(elem.value))
                actions.append(ScrubAction(tag, keyword, "uid_remapped", depth))

    # File meta information can also carry the SOP instance UID.
    if hasattr(ds, "file_meta") and ds.file_meta is not None:
        meta = ds.file_meta
        if "MediaStorageSOPInstanceUID" in meta and meta.MediaStorageSOPInstanceUID:
            meta.MediaStorageSOPInstanceUID = mapper.map(str(meta.MediaStorageSOPInstanceUID))
            actions.append(
                ScrubAction("(0002,0003)", "MediaStorageSOPInstanceUID", "uid_remapped", 0)
            )

    ds.PatientIdentityRemoved = "YES"
    ds.DeidentificationMethod = DEIDENTIFICATION_METHOD
    actions.append(ScrubAction("(0012,0062)", "PatientIdentityRemoved", "marker_set", 0))
    actions.append(ScrubAction("(0012,0063)", "DeidentificationMethod", "marker_set", 0))
    return actions


def scrub_file(src, dst, mapper: UIDMapper) -> list[ScrubAction]:
    """Read a DICOM file, scrub its header, and write it to ``dst``.

    Pixel data is not touched here. Burned-in text is handled by
    :mod:`deid.burned_in`.
    """
    ds = pydicom.dcmread(src)
    actions = scrub_dataset(ds, mapper)
    ds.save_as(dst, enforce_file_format=True)
    return actions
