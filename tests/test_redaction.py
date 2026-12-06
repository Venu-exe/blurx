"""Opaque redaction detection must warn without ever inventing content."""

from __future__ import annotations

import numpy as np

from blurx.redaction import detect_opaque_regions


def _load(png: bytes) -> np.ndarray:
    import cv2

    return cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)


def test_solid_bar_is_detected(redacted_png):
    regions = detect_opaque_regions(_load(redacted_png))

    assert len(regions) == 1
    region = regions[0]
    assert region["kind"] == "possible_opaque_redaction"
    assert region["w"] > region["h"]
    assert region["area_fraction"] > 0.01


def test_plain_text_is_not_reported_as_redaction(clean_code_png):
    assert detect_opaque_regions(_load(clean_code_png)) == []


def test_document_is_not_reported_as_redaction(document_png):
    assert detect_opaque_regions(_load(document_png)) == []


def test_dark_theme_screenshot_is_skipped():
    dark = np.full((200, 300, 3), 18, dtype=np.uint8)
    assert detect_opaque_regions(dark) == []


def test_blank_image_has_no_regions():
    blank = np.full((120, 200, 3), 255, dtype=np.uint8)
    assert detect_opaque_regions(blank) == []


def test_small_dark_blob_is_ignored():
    image = np.full((400, 600, 3), 255, dtype=np.uint8)
    image[100:110, 100:110] = 0
    assert detect_opaque_regions(image) == []


def test_bar_touching_two_edges_is_ignored():
    # A full-width strip looks like a scanned border or UI chrome, not redaction.
    image = np.full((300, 500, 3), 255, dtype=np.uint8)
    image[120:160, :] = 0
    assert detect_opaque_regions(image) == []


def test_redacted_sample_from_ui_is_flagged():
    from pathlib import Path

    import cv2
    import pytest

    path = (
        Path(__file__).resolve().parents[1]
        / "blurx"
        / "web"
        / "static"
        / "samples"
        / "redacted.png"
    )
    if not path.is_file():
        pytest.skip("bundled samples have not been generated")
    regions = detect_opaque_regions(cv2.imread(str(path)))
    assert regions
    assert regions[0]["kind"] == "possible_opaque_redaction"
