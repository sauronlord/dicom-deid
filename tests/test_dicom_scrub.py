import pydicom

from deid.dicom_scrub import UIDMapper, scrub_file


def test_direct_identifiers_are_blanked(raw_dicom, tmp_path):
    out = tmp_path / "out.dcm"
    scrub_file(raw_dicom, out, UIDMapper(key=b"k" * 32))
    ds = pydicom.dcmread(out)
    assert str(ds.PatientName) == ""
    assert str(ds.PatientID) == ""
    assert str(ds.InstitutionName) == ""
    assert str(ds.ReferringPhysicianName) == ""
    assert str(ds.AccessionNumber) == ""


def test_dates_keep_only_year_and_times_are_removed(raw_dicom, tmp_path):
    out = tmp_path / "out.dcm"
    scrub_file(raw_dicom, out, UIDMapper(key=b"k" * 32))
    ds = pydicom.dcmread(out)
    assert str(ds.PatientBirthDate) == "19800101"
    assert str(ds.StudyDate) == "20240101"
    assert str(ds.StudyTime) == ""


def test_private_tags_are_removed(raw_dicom, tmp_path):
    out = tmp_path / "out.dcm"
    scrub_file(raw_dicom, out, UIDMapper(key=b"k" * 32))
    ds = pydicom.dcmread(out)
    assert not any(elem.tag.is_private for elem in ds)


def test_uids_change_but_stay_consistent_within_a_run(raw_dicom, tmp_path):
    original = pydicom.dcmread(raw_dicom)
    mapper = UIDMapper(key=b"k" * 32)
    out = tmp_path / "out.dcm"
    scrub_file(raw_dicom, out, mapper)
    scrubbed = pydicom.dcmread(out)

    assert scrubbed.StudyInstanceUID != original.StudyInstanceUID
    assert scrubbed.SOPInstanceUID != original.SOPInstanceUID
    assert scrubbed.file_meta.MediaStorageSOPInstanceUID == scrubbed.SOPInstanceUID
    # Class UIDs are standard values and must not change.
    assert scrubbed.SOPClassUID == original.SOPClassUID


def test_same_key_gives_same_mapping_and_different_key_differs(raw_dicom, tmp_path):
    a = tmp_path / "a.dcm"
    b = tmp_path / "b.dcm"
    c = tmp_path / "c.dcm"
    scrub_file(raw_dicom, a, UIDMapper(key=b"k" * 32))
    scrub_file(raw_dicom, b, UIDMapper(key=b"k" * 32))
    scrub_file(raw_dicom, c, UIDMapper(key=b"j" * 32))
    assert pydicom.dcmread(a).StudyInstanceUID == pydicom.dcmread(b).StudyInstanceUID
    assert pydicom.dcmread(a).StudyInstanceUID != pydicom.dcmread(c).StudyInstanceUID


def test_deidentification_markers_are_set(raw_dicom, tmp_path):
    out = tmp_path / "out.dcm"
    scrub_file(raw_dicom, out, UIDMapper(key=b"k" * 32))
    ds = pydicom.dcmread(out)
    assert str(ds.PatientIdentityRemoved) == "YES"
    assert "dicom-deid" in str(ds.DeidentificationMethod)


def test_action_log_does_not_contain_original_values(raw_dicom, tmp_path):
    actions = scrub_file(raw_dicom, tmp_path / "out.dcm", UIDMapper(key=b"k" * 32))
    serialized = repr(actions)
    assert "TESTPATIENT" not in serialized
    assert "SYN0001" not in serialized
    assert any(a.keyword == "PatientName" and a.action == "blanked" for a in actions)
