# dicom-deid

A prototype that removes patient identifiers from medical images so they can be shared for research. It handles three places identifiers hide:

1. **DICOM headers**: names, IDs, dates, physicians, institutions, and vendor private tags.
2. **Burned-in text**: labels drawn into the pixels, found with OCR and painted over.
3. **Image metadata**: text chunks, EXIF, and XMP in ordinary PNG, JPEG, and TIFF files.

Every change is written to a hash-chained audit log. An independent verifier then checks the output and reports whether any identifier remains.

> **Status: prototype.** It is validated only on synthetic data. It has not been evaluated on clinical images or reviewed for regulatory compliance. See [Limitations](#limitations) before using it on real data.

## Quick start

Requires Python 3.10+ and the Tesseract OCR engine (`apt install tesseract-ocr` on Debian/Ubuntu, `brew install tesseract` on macOS).

```bash
pip install -e ".[dev]"
pytest                     # unit and end-to-end tests
bash scripts/demo.sh       # full demo on synthetic data, writes ./work/
```

The demo creates synthetic patients with fake names and IDs, shows the verifier failing on the untouched batch, scrubs the batch, shows the verifier passing on the output, and checks the audit log.

## Usage

```bash
# 1. Scrub a directory tree. Appends to the audit log.
deid scrub data/raw data/scrubbed --audit audit.jsonl --uid-key "$DEID_KEY"

# 2. Verify the output independently, optionally against the originals.
deid verify data/scrubbed --input data/raw --known-id "SMITH" --report report.json

# 3. Check the audit log has not been altered.
deid audit-verify audit.jsonl
```

Options for `scrub`:

| Option | Meaning |
|---|---|
| `--burn-in all` (default) | Paint over every word the OCR engine reads. Safest, because OCR misses text. |
| `--burn-in pattern` | Paint only identifier-like words: long digit runs, `NAME^NAME`, upper-case codes, dates. Keeps more image content but can miss other identifiers. |
| `--burn-in off` | Leave pixels alone. Header and metadata scrubbing still run. |
| `--uid-key` | Hex key for UID remapping. The same key gives the same new UIDs across runs, so related files still link. Without it, UIDs differ on every run. |
| `--keep-private` | Keep vendor private tags. Off by default. |

## How it works

```
raw/ ──► scrub (headers, pixels, metadata) ──► scrubbed/
            │                                      │
            ▼                                      ▼
        audit.jsonl ◄── appends ──          verify (independent)
                                                   │
                                                   ▼
                                              report.json
```

- **Header rules** (`dicom_scrub.py`) follow the spirit of DICOM PS3.15 Annex E. Direct identifiers are blanked. Dates keep only the year, set to January 1st. Times are removed. Private tags are removed. UIDs are remapped with HMAC-SHA256 under the key, so the original UIDs cannot be recovered from the output.
- **Burned-in redaction** (`burned_in.py`) runs Tesseract on each frame, paints the word boxes, and repeats until a pass finds nothing new (up to three passes). A single pass is not enough: in the synthetic batch, one ID was only readable after its neighbouring label was masked.
- **Metadata stripping** (`image_metadata.py`) rebuilds raster images from their pixel values, so no container metadata survives.
- **Verifier** (`verify.py`) checks each output file for:
  - private tags, identifier fields that are not blank, dates that are not year-only, and times that remain;
  - original UIDs or identifier tokens from the originals appearing anywhere in the output;
  - its own OCR pass over the output pixels, flagging identifier-like words and known identifiers.

  It does not import the scrubbing code. A test enforces this. It reports tags and box positions, never identifier values.
- **Audit log** (`audit.py`) is JSON Lines. Each record stores the SHA-256 of its own body and of the previous record, so editing, reordering, or deleting a record breaks the chain. It stores input and output file hashes and action counts. It does not store identifier values, and it stores a hash of each relative path because file names can carry IDs.
- **Quality metrics** (`quality.py`) report, per image, the fraction of pixels changed, the bounding box of the change, and PSNR.

## Results on the synthetic demo

Output of `scripts/demo.sh`:

| Check | Untouched batch | After scrubbing |
|---|---|---|
| Files passing the independent verifier | 0 / 9 | 9 / 9 |
| OCR words remaining on pixels (all files) | 7–8 per file | 0 per file |
| Audit chain | n/a | intact |

Pixel change on the synthetic images (from the audit log):

| Item | Value |
|---|---|
| Boxes painted per image | 7–9 |
| Fraction of pixels changed | 7.7% – 9.4% |
| PSNR between original and scrubbed images | 16.7 – 18.6 dB |

These numbers come from simple synthetic images with large text. They do not show diagnostic quality on real scans, which would have more anatomy near the text and more varied backgrounds.

## Verification and what it can and cannot show

The success criteria from the project brief were:

- **Zero identifiers found by an independent checker on a test batch.** The verifier is independent in code: separate keywords, patterns, and checks. It is not independent in OCR engine: it uses Tesseract, like the scrubber. An identifier that Tesseract cannot read will not be caught by either pass. Pixel-level checks should be complemented with a manual review sample.
- **Minimal loss of diagnostic quality.** This prototype measures how much of the image changed, not whether the remaining image is diagnostically adequate. Judging that requires a radiologist or a downstream task, and it has not been done.
- **A verifiable audit log.** Demonstrated: the hash chain detects edits and deletions (see `tests/test_audit_and_quality.py`). The log is only as trustworthy as its storage. A real deployment should write it somewhere the operator cannot silently rewrite.

## Limitations

- **Not a compliance tool.** HIPAA Safe Harbor, GDPR, and institutional policy may require expert determination or human review before sharing. Automated scrubbing does not settle that.
- **OCR is imperfect.** Tesseract misses some text and misreads characters (for example, `0` as `O`). Repeated passes reduce misses but do not remove them.
- **Header rules are a subset.** They cover the common direct identifiers, not every element in PS3.15 Annex E. Free-text fields such as `ImageComments` are blanked as a conservative choice.
- **File names are not scrubbed.** Output names mirror input names so that verification can pair files. Names such as `PATIENTID_slice01.dcm` still carry identifiers. Rename files before sharing.
- **JPEG is lossy.** Re-saving a JPEG changes its pixels slightly. Use PNG or TIFF for diagnostic images where that matters.
- **Compressed DICOM is refused.** Decompress it first, so that the painted pixels are what gets stored.
- **UID key handling is the operator's responsibility.** A random key means UIDs differ across runs. A stored key means anyone with it can reproduce the mapping for known UIDs.
- **Only single-frame and multi-frame grayscale or RGB pixel data are handled.** Other photometric types are not tested.

## Repository layout

```
src/deid/
  dicom_scrub.py     header rules and keyed UID remapping
  burned_in.py       OCR-based pixel redaction (DICOM frames and rasters)
  image_metadata.py  metadata stripping for raster images
  verify.py          independent verifier (no imports from scrubbing code)
  audit.py           hash-chained audit log
  quality.py         per-image change metrics
  pipeline.py        batch orchestration
  cli.py             `deid` command
  synthetic.py       fake-identifier test data generator
tests/               unit, verifier-independence, and end-to-end tests
scripts/demo.sh      end-to-end demo on synthetic data
examples/            synthetic batch example
.github/workflows/   CI: install Tesseract, run tests and demo
```

## Licence

Not yet chosen. Add a licence before accepting outside contributions.
