"""Command-line interface: ``deid scrub``, ``deid verify``, ``deid audit-verify``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from deid.audit import AuditLog, verify_log
from deid.burned_in import MODES
from deid.pipeline import Options, scrub_tree
from deid.verify import verify_tree


def _key_from_args(args) -> bytes | None:
    raw = args.uid_key or os.environ.get("DEID_UID_KEY")
    if not raw:
        return None
    try:
        return bytes.fromhex(raw)
    except ValueError:
        return raw.encode("utf-8")


def cmd_scrub(args) -> int:
    opts = Options(
        burn_in=args.burn_in,
        min_conf=args.min_conf,
        key=_key_from_args(args),
        keep_private=args.keep_private,
    )
    if opts.key is None:
        print("note: no UID key given; UIDs will differ on every run", file=sys.stderr)
    audit = AuditLog(Path(args.audit))
    results = scrub_tree(Path(args.input), Path(args.output), opts, audit)
    for r in results:
        print(f"{r.status:9s} {r.relative}  boxes={r.boxes_painted}" + (f"  ({r.detail})" if r.detail else ""))
    print(f"\n{sum(r.status == 'scrubbed' for r in results)} scrubbed, "
          f"{sum(r.status != 'scrubbed' for r in results)} skipped or failed. audit: {args.audit}")
    return 1 if any(r.status == "error" for r in results) else 0


def cmd_verify(args) -> int:
    reports = verify_tree(
        Path(args.output),
        Path(args.input) if args.input else None,
        known=args.known_id or [],
        check_pixels_enabled=not args.no_pixels,
    )
    failed = [r for r in reports if not r.passed]
    for r in reports:
        status = "PASS" if r.passed else "FAIL"
        rules = sorted({f.rule for f in r.findings})
        print(f"{status}  {r.file}  ocr_words={r.ocr_words_seen}" + (f"  {rules}" if rules else ""))
    print(f"\n{len(reports) - len(failed)}/{len(reports)} files passed.")
    if args.report:
        Path(args.report).write_text(json.dumps([r.to_dict() for r in reports], indent=2))
        print(f"report written: {args.report}")
    return 1 if failed or not reports else 0


def cmd_audit_verify(args) -> int:
    ok, problems = verify_log(Path(args.log))
    if ok:
        print("audit log verified: chain intact")
        return 0
    for p in problems:
        print(p)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deid", description="De-identify medical images.")
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scrub", help="scrub headers and burned-in text, write audit log")
    s.add_argument("input")
    s.add_argument("output")
    s.add_argument("--audit", required=True, help="path of the JSON Lines audit log to append to")
    s.add_argument("--burn-in", choices=MODES, default="all")
    s.add_argument("--min-conf", type=float, default=30.0)
    s.add_argument("--uid-key", help="hex key for stable UID remapping (or set DEID_UID_KEY)")
    s.add_argument("--keep-private", action="store_true", help="keep vendor private tags")
    s.set_defaults(func=cmd_scrub)

    v = sub.add_parser("verify", help="independently check scrubbed output")
    v.add_argument("output")
    v.add_argument("--input", help="original directory, enables leak checks against originals")
    v.add_argument("--known-id", action="append", help="a known identifier to search for (repeatable)")
    v.add_argument("--no-pixels", action="store_true", help="skip OCR of pixel data")
    v.add_argument("--report", help="write a JSON report here")
    v.set_defaults(func=cmd_verify)

    a = sub.add_parser("audit-verify", help="check that the audit log chain is intact")
    a.add_argument("log")
    a.set_defaults(func=cmd_audit_verify)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
