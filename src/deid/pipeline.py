"""Run the full de-identification pipeline over a directory tree.

For each DICOM file: scrub the header, redact burned-in pixel text, and record
every action in the audit log. For each raster image: strip metadata, redact
burned-in text, and record the same. Other files are skipped and logged.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pydicom
from PIL import Image

from deid import __version__
from deid.audit import AuditLog
from deid.burned_in import MODES, redact_dicom_pixels, redact_raster
from deid.dicom_scrub import UIDMapper, scrub_dataset
from deid.image_metadata import strip_metadata
from deid.quality import change_stats
from deid.verify import DICOM_SUFFIXES, IMAGE_SUFFIXES


@dataclass
class Options:
    burn_in: str = "all"
    min_conf: float = 30.0
    key: bytes | None = None
    keep_private: bool = False

    def __post_init__(self):
        if self.burn_in not in MODES:
            raise ValueError(f"burn_in must be one of {MODES}")


@dataclass
class FileResult:
    relative: str
    status: str  # "scrubbed", "skipped" or "error"
    detail: str = ""
    boxes_painted: int = 0
    action_counts: dict = field(default_factory=dict)
    change: dict = field(default_factory=dict)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# File names are not scrubbed: output paths mirror input paths so that the
# verifier can pair files. The audit log stores only a hash of each path,
# because names such as "PATIENTID_slice01.dcm" are identifiers too.


def _scrub_dicom(src: Path, dst: Path, opts: Options, mapper: UIDMapper) -> FileResult:
    rel = src.name
    ds = pydicom.dcmread(src)
    before = ds.pixel_array.copy() if "PixelData" in ds else None
    actions = scrub_dataset(ds, mapper, keep_private=opts.keep_private)
    painted = redact_dicom_pixels(ds, mode=opts.burn_in, min_conf=opts.min_conf)
    change = {}
    if before is not None:
        after = ds.pixel_array
        if before.ndim == 2:
            change = change_stats(before, after)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(dst, enforce_file_format=True)
    return FileResult(
        relative=rel,
        status="scrubbed",
        boxes_painted=painted,
        action_counts=dict(Counter(a.action for a in actions)),
        change=change,
    )


def _scrub_raster(src: Path, dst: Path, opts: Options) -> FileResult:
    img = Image.open(src)
    img.load()
    clean, removed = strip_metadata(img)
    redacted, painted = redact_raster(clean, mode=opts.burn_in, min_conf=opts.min_conf)
    change = {}
    if clean.mode in ("L", "RGB", "RGBA"):
        change = change_stats(np.asarray(clean), np.asarray(redacted))
    dst.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs = {"quality": 95} if dst.suffix.lower() in {".jpg", ".jpeg"} else {}
    redacted.save(dst, **save_kwargs)
    return FileResult(
        relative=src.name,
        status="scrubbed",
        boxes_painted=painted,
        action_counts={"metadata_removed": len(removed)} if removed else {},
        change=change,
    )


def scrub_tree(in_dir: Path, out_dir: Path, opts: Options, audit: AuditLog) -> list[FileResult]:
    in_dir, out_dir = Path(in_dir), Path(out_dir)
    mapper = UIDMapper(key=opts.key)
    audit.record(
        "run_start",
        tool=__version__,
        burn_in=opts.burn_in,
        min_conf=opts.min_conf,
        uid_key="random" if mapper.key_is_random else "provided",
        keep_private=opts.keep_private,
    )

    results: list[FileResult] = []
    for src in sorted(p for p in in_dir.rglob("*") if p.is_file()):
        rel = src.relative_to(in_dir)
        dst = out_dir / rel
        suffix = src.suffix.lower()
        in_hash = _sha256(src)
        try:
            if suffix in DICOM_SUFFIXES:
                result = _scrub_dicom(src, dst, opts, mapper)
            elif suffix in IMAGE_SUFFIXES:
                result = _scrub_raster(src, dst, opts)
            else:
                result = FileResult(relative=str(rel), status="skipped", detail="unsupported type")
        except (ValueError, OSError) as exc:
            result = FileResult(relative=str(rel), status="error", detail=type(exc).__name__)
        result.relative = str(rel)

        out_hash = _sha256(dst) if result.status == "scrubbed" and dst.exists() else None
        audit.record(
            "file",
            path_sha256=hashlib.sha256(str(rel).encode("utf-8")).hexdigest(),
            status=result.status,
            detail=result.detail,
            input_sha256=in_hash,
            output_sha256=out_hash,
            boxes_painted=result.boxes_painted,
            action_counts=result.action_counts,
            change=result.change,
        )
        results.append(result)

    audit.record(
        "run_end",
        scrubbed=sum(r.status == "scrubbed" for r in results),
        skipped=sum(r.status == "skipped" for r in results),
        errors=sum(r.status == "error" for r in results),
    )
    return results
