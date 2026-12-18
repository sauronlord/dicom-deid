"""Write a synthetic test batch (fake identifiers only) to a directory."""

import sys
from pathlib import Path

from deid.synthetic import make_batch

if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "work/input")
    files = make_batch(out, slices_per_patient=2)
    print(f"wrote {len(files)} synthetic files to {out}")
