"""Heuristic detection of opaque redaction bars.

This exists purely to warn users when content is very likely unrecoverable.
It does not attempt to reconstruct anything behind a bar.

The detector looks for large *solid* dark rectangles. Text strokes are only a
few pixels thick, so a rectangular morphological opening removes them while
keeping filled bars. Each candidate is then re-checked against the raw dark
mask so a cluster of text can never be mistaken for a redaction.
"""

from __future__ import annotations

import cv2
import numpy as np


def _solid_fraction(dark: np.ndarray, x: int, y: int, w: int, h: int) -> float:
    patch = dark[y : y + h, x : x + w]
    if patch.size == 0:
        return 0.0
    return float(patch.mean())


def detect_opaque_regions(image_bgr: np.ndarray) -> list[dict]:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY) if image_bgr.ndim == 3 else image_bgr
    height, width = gray.shape[:2]
    area = height * width
    if area == 0:
        return []

    dark = (gray < 45).astype(np.uint8)
    dark_ratio = float(dark.mean())
    if dark_ratio > 0.55:
        # Likely a dark-theme screenshot, not redaction bars.
        return []

    # Opening with a rectangle wider/taller than a glyph stroke strips text and
    # leaves only filled areas such as redaction bars and solid image blocks.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 7))
    solid = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel, iterations=1)
    contours, _ = cv2.findContours(solid, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    minimum_area = max(800, int(area * 0.004))
    regions: list[dict] = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        box_area = w * h
        if box_area < minimum_area:
            continue
        if box_area > area * 0.5:
            continue
        if w < 36 or h < 10:
            continue
        if _solid_fraction(dark, x, y, w, h) < 0.88:
            continue
        if w / float(h) < 1.1:
            continue
        touches = sum(
            [x <= 1, y <= 1, x + w >= width - 1, y + h >= height - 1]
        )
        if touches >= 2:
            continue
        regions.append(
            {
                "x": int(x),
                "y": int(y),
                "w": int(w),
                "h": int(h),
                "area_fraction": round(box_area / area, 4),
                "kind": "possible_opaque_redaction",
            }
        )
    regions.sort(key=lambda item: item["area_fraction"], reverse=True)
    return regions[:5]
