"""Line-level fusion across OCR passes."""

from __future__ import annotations

from blurx.config import FusionSettings
from blurx.fusion import (
    FusedPage,
    fuse_passes,
    line_similarity,
    normalise_for_match,
)
from blurx.ocr.base import BBox, OcrLine, OcrPass, OcrWord


def _word(text: str, x: float, confidence: float) -> OcrWord:
    return OcrWord(
        text=text,
        confidence=confidence,
        bbox=BBox(x=x, y=0.1, width=0.01 * len(text), height=0.03),
    )


def _line(text: str, confidence: float, y: float = 0.1) -> OcrLine:
    words = []
    cursor = 0.02
    for token in text.split(" "):
        word = _word(token, cursor, confidence)
        words.append(word)
        cursor += word.bbox.width + 0.01
    return OcrLine(
        text=text,
        confidence=confidence,
        bbox=BBox(0.02, y, 0.6, 0.03),
        words=words,
    )


def _pass(texts: list[str], confidence: float, variant: str, psm: int) -> OcrPass:
    return OcrPass(
        variant=variant,
        psm=psm,
        lines=[_line(text, confidence, y=0.1 + index * 0.1) for index, text in enumerate(texts)],
        image_width=100,
        image_height=100,
    )


def test_normalise_for_match_collapses_whitespace_and_case():
    assert normalise_for_match("  Hello   World \n") == "hello world"


def test_line_similarity_bounds():
    assert line_similarity("same text", "same text") == 1.0
    assert line_similarity("", "") == 1.0
    assert line_similarity("abc", "xyz") < 0.5


def test_fusion_of_identical_passes_has_full_agreement():
    passes = [
        _pass(["def f():", "return 1"], 90.0, "original", 6),
        _pass(["def f():", "return 1"], 88.0, "sharpened", 6),
    ]
    page = fuse_passes(passes, FusionSettings())

    assert isinstance(page, FusedPage)
    assert page.text == "def f():\nreturn 1"
    assert page.line_count == 2
    assert page.passes_used == 2
    assert page.agreement == 1.0
    assert page.mean_confidence == 90.0
    assert all(line.support == 2 for line in page.lines)


def test_fusion_ignores_passes_without_text():
    passes = [
        _pass(["print(1)"], 80.0, "original", 6),
        OcrPass(variant="empty", psm=3, lines=[], image_width=100, image_height=100),
    ]
    page = fuse_passes(passes, FusionSettings())
    assert page.passes_used == 1
    assert page.text == "print(1)"


def test_fusion_with_no_text_returns_empty_page():
    page = fuse_passes([], FusionSettings())
    assert page.lines == []
    assert page.has_text is False
    assert page.text == ""
    assert page.agreement == 0.0


def test_fusion_prefers_high_confidence_baseline():
    low = _pass(["value = 1"], 40.0, "noisy", 6)
    high = _pass(["value = 1"], 95.0, "clean", 6)
    page = fuse_passes([low, high], FusionSettings())
    assert page.baseline_variant == "clean"
    assert page.mean_confidence == 95.0
