"""Generate synthetic test images with fake identifiers.

Nothing here contains real patient data. Names, IDs and dates are invented
and exist only so that the de-identification pipeline has something to find.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid
from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def render_text_image(lines: list[str], size: tuple[int, int] = (512, 512)) -> np.ndarray:
    """Render high-contrast text onto a grayscale uint8 canvas.

    The text is drawn as burned-in overlay, similar to patient labels that
    ultrasound and screenshot exports often contain.
    """
    canvas = Image.new("L", size, color=0)
    draw = ImageDraw.Draw(canvas)
    font = _font(30)
    y = 20
    for line in lines:
        draw.text((20, y), line, fill=255, font=font)
        y += 50
    # A faint gradient stands in for anatomy so that masking has to be measured
    # against real image content rather than a flat background.
    gradient = np.tile(np.linspace(20, 90, size[0], dtype=np.uint8), (size[1], 1))
    arr = np.maximum(np.asarray(canvas, dtype=np.uint8), gradient)
    return arr


def make_dicom(
    path: Path,
    patient_name: str,
    patient_id: str,
    birth_date: str,
    study_date: str,
    burned_in_lines: list[str],
) -> Path:
    """Write a synthetic single-frame MR-like DICOM file with identifiers in
    both header tags and burned-in pixel text."""
    pixels = render_text_image(burned_in_lines)

    ds = Dataset()
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.4"  # MR Image Storage
    ds.SOPInstanceUID = generate_uid()
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.FrameOfReferenceUID = generate_uid()
    ds.PatientName = patient_name
    ds.PatientID = patient_id
    ds.PatientBirthDate = birth_date
    ds.PatientSex = "F"
    ds.PatientAge = "044Y"
    ds.StudyDate = study_date
    ds.StudyTime = "101530"
    ds.AccessionNumber = "ACC-" + patient_id[-4:]
    ds.InstitutionName = "Example Test Hospital"
    ds.ReferringPhysicianName = "DR^TEST^SYNTHETIC"
    ds.StudyDescription = "Synthetic brain MRI"
    ds.SeriesDescription = "T1 axial"
    ds.Modality = "MR"
    ds.ImageComments = "Scanned for " + patient_name
    ds.Rows, ds.Columns = pixels.shape
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelData = pixels.tobytes()
    # A private tag that a generic scrubber must remove.
    ds.add_new(0x00991001, "LO", "VENDOR-SECRET-" + patient_id)

    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.is_little_endian = True
    ds.is_implicit_VR = False

    path.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(path, enforce_file_format=True)
    return path


def make_png(path: Path, lines: list[str]) -> Path:
    """Write a synthetic screenshot-style PNG with a text-bearing EXIF-like
    comment in its metadata."""
    from PIL.PngImagePlugin import PngInfo

    arr = render_text_image(lines)
    info = PngInfo()
    info.add_text("Patient", " ".join(lines[:1]))
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr, mode="L").save(path, pnginfo=info)
    return path


SAMPLE_PATIENTS = [
    ("TESTPATIENT^ALPHA", "SYN0001", "19800512", "20240103"),
    ("TESTPATIENT^BRAVO", "SYN0002", "19751130", "20240117"),
    ("TESTPATIENT^CHARLIE", "SYN0003", "19900707", "20240221"),
]


def make_batch(out_dir: Path, slices_per_patient: int = 2) -> list[Path]:
    """Create a small synthetic batch: DICOM slices plus one PNG per patient."""
    written: list[Path] = []
    for name, pid, birth, study in SAMPLE_PATIENTS:
        lines = [name.replace("^", " "), f"ID {pid}", f"DOB {birth}", f"DATE {study}"]
        for i in range(slices_per_patient):
            written.append(
                make_dicom(out_dir / f"{pid}_slice{i:02d}.dcm", name, pid, birth, study, lines)
            )
        written.append(make_png(out_dir / f"{pid}_screenshot.png", lines))
    return written
