"""Measure how much an image changed when identifiers were removed.

Diagnostic quality cannot be scored automatically in general. These numbers are
proxies: how many pixels changed, how large the changed area is, and how far
the values moved. They make the cost of redaction visible per image. A
radiologist or downstream task still has to judge whether the remaining image
is diagnostically adequate.
"""

from __future__ import annotations

import numpy as np


def change_stats(original: np.ndarray, redacted: np.ndarray) -> dict:
    if original.shape != redacted.shape:
        raise ValueError("arrays must have the same shape")
    a = original.astype(np.float64)
    b = redacted.astype(np.float64)
    changed = a != b
    total = int(changed.size)
    n_changed = int(changed.sum())

    if n_changed:
        rows = np.where(changed.reshape(changed.shape[0], -1).any(axis=1))[0]
        cols = np.where(changed.reshape(changed.shape[0], changed.shape[1], -1).any(axis=(0, 2)))[0]
        bbox = [int(rows.min()), int(cols.min()), int(rows.max()), int(cols.max())]
        mean_abs = float(np.abs(a - b)[changed].mean())
    else:
        bbox = None
        mean_abs = 0.0

    mse = float(((a - b) ** 2).mean())
    peak = float(max(np.abs(a).max(), np.abs(b).max(), 1.0))
    psnr = float("inf") if mse == 0 else float(10 * np.log10(peak * peak / mse))
    return {
        "changed_pixels": n_changed,
        "changed_fraction": round(n_changed / total, 6) if total else 0.0,
        "changed_bbox_rc": bbox,
        "mean_abs_change_on_changed": round(mean_abs, 3),
        "psnr_db": None if psnr == float("inf") else round(psnr, 2),
    }
