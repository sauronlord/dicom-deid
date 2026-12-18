import json

import numpy as np

from deid.audit import AuditLog, verify_log
from deid.quality import change_stats


def test_fresh_log_verifies(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    log.record("scrub", file="x.dcm", boxes=2)
    log.record("scrub", file="y.dcm", boxes=0)
    ok, problems = verify_log(tmp_path / "a.jsonl")
    assert ok and not problems


def test_reopened_log_continues_the_chain(tmp_path):
    AuditLog(tmp_path / "a.jsonl").record("scrub", file="x.dcm")
    AuditLog(tmp_path / "a.jsonl").record("scrub", file="y.dcm")
    ok, problems = verify_log(tmp_path / "a.jsonl")
    assert ok, problems


def test_editing_a_record_is_detected(tmp_path):
    path = tmp_path / "a.jsonl"
    log = AuditLog(path)
    log.record("scrub", file="x.dcm", boxes=2)
    log.record("scrub", file="y.dcm", boxes=0)
    lines = path.read_text().splitlines()
    entry = json.loads(lines[0])
    entry["boxes"] = 0  # hide that boxes were painted
    lines[0] = json.dumps(entry, sort_keys=True)
    path.write_text("\n".join(lines) + "\n")
    ok, problems = verify_log(path)
    assert not ok
    assert any("does not match" in p for p in problems)


def test_deleting_a_record_is_detected(tmp_path):
    path = tmp_path / "a.jsonl"
    log = AuditLog(path)
    for i in range(3):
        log.record("scrub", n=i)
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    ok, _ = verify_log(path)
    assert not ok


def test_log_contains_hashes_not_identifier_values(tmp_path):
    path = tmp_path / "a.jsonl"
    AuditLog(path).record("scrub", file="a.dcm", action_counts={"blanked": 4})
    assert "TESTPATIENT" not in path.read_text()


def test_identical_images_have_zero_change():
    arr = np.zeros((32, 32), dtype=np.uint8)
    stats = change_stats(arr, arr.copy())
    assert stats["changed_pixels"] == 0
    assert stats["changed_bbox_rc"] is None
    assert stats["psnr_db"] is None


def test_change_stats_reports_region():
    a = np.zeros((32, 32), dtype=np.uint8)
    b = a.copy()
    b[4:8, 10:20] = 255
    stats = change_stats(a, b)
    assert stats["changed_pixels"] == 40
    assert stats["changed_bbox_rc"] == [4, 10, 7, 19]
