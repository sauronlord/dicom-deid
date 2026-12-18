import sys
from pathlib import Path

# Allow running the tests from a fresh checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402

from deid.synthetic import make_dicom  # noqa: E402

PATIENT = ("TESTPATIENT^ALPHA", "SYN0001", "19800512", "20240103")


@pytest.fixture
def raw_dicom(tmp_path):
    name, pid, birth, study = PATIENT
    lines = ["TESTPATIENT ALPHA", "ID SYN0001", "DOB 19800512"]
    return make_dicom(tmp_path / "raw.dcm", name, pid, birth, study, lines)
