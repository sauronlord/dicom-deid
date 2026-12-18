import pydicom
import pytest

from deid import verify as verifier
from deid.cli import main
from deid.synthetic import make_batch

needs_ocr = pytest.mark.skipif(verifier.pytesseract is None, reason="pytesseract not installed")


@pytest.fixture
def batch(tmp_path):
    src = tmp_path / "in"
    make_batch(src, slices_per_patient=2)
    return src


@needs_ocr
def test_verify_passes_after_scrub(batch, tmp_path, capsys):
    out = tmp_path / "out"
    audit = tmp_path / "audit.jsonl"
    main(["scrub", str(batch), str(out), "--audit", str(audit), "--uid-key", "00" * 32])
    capsys.readouterr()
    code = main(["verify", str(out), "--input", str(batch), "--known-id", "TESTPATIENT", "--known-id", "ALPHA"])
    text = capsys.readouterr().out
    assert code == 0, text
    assert "FAIL" not in text


@needs_ocr
def test_verify_fails_on_unscrubbed_input(batch, capsys):
    code = main(["verify", str(batch), "--known-id", "TESTPATIENT"])
    assert code == 1
    assert "FAIL" in capsys.readouterr().out


def test_scrubbed_headers_have_no_patient_name(batch, tmp_path, capsys):
    out = tmp_path / "out"
    main(["scrub", str(batch), str(out), "--audit", str(tmp_path / "a.jsonl"), "--burn-in", "off"])
    capsys.readouterr()
    ds = pydicom.dcmread(next(out.glob("*.dcm")))
    assert str(ds.PatientName) == ""


def test_audit_log_verifies_after_run(batch, tmp_path, capsys):
    audit = tmp_path / "audit.jsonl"
    main(["scrub", str(batch), str(tmp_path / "out"), "--audit", str(audit)])
    capsys.readouterr()
    assert main(["audit-verify", str(audit)]) == 0
    assert "chain intact" in capsys.readouterr().out


def test_tampered_audit_log_fails_verification(batch, tmp_path, capsys):
    audit = tmp_path / "audit.jsonl"
    main(["scrub", str(batch), str(tmp_path / "out"), "--audit", str(audit)])
    capsys.readouterr()
    lines = audit.read_text().splitlines()
    idx = next(i for i, line in enumerate(lines) if '"event": "file"' in line)
    lines[idx] = lines[idx].replace('"boxes_painted": ', '"boxes_painted": 999, "x": ', 1)
    audit.write_text("\n".join(lines) + "\n")
    assert main(["audit-verify", str(audit)]) == 1


def test_audit_log_has_no_identifier_values(batch, tmp_path, capsys):
    audit = tmp_path / "audit.jsonl"
    main(["scrub", str(batch), str(tmp_path / "out"), "--audit", str(audit)])
    capsys.readouterr()
    content = audit.read_text()
    for token in ("TESTPATIENT", "SYN0001", "ALPHA", "_slice", "screenshot"):
        assert token not in content
