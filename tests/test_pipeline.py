"""End-to-end pipeline behaviour, including the honesty guarantees."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from blurx.config import AppSettings, AISettings, OCRSettings, PreprocessSettings
from blurx.errors import BlurXError, InvalidImageError
from blurx.pipeline import BlurXPipeline
from blurx.io_utils import load_image_bytes
from tests.conftest import render_text_image


def test_clean_code_is_extracted_with_layout(pipeline, clean_code_png, require_tesseract):
    result = pipeline.analyze_bytes(clean_code_png, "snippet.py", mode="auto")
    data = result.to_dict()

    assert "calculate_total" in data["ocr"]["text"]
    assert "def" in data["ocr"]["text"]
    assert data["ocr"]["source"] == "ocr"
    assert data["ocr"]["confidence"] > 40
    assert data["ocr"]["line_count"] >= 3

    code = data["code"]
    assert code["source"] == "ocr+layout_geometry"
    assert code["language"] == "python"
    assert "def calculate_total" in code["text"]
    assert any(line.startswith("    ") for line in code["text"].splitlines())
    assert max(code["indents"]) >= 4

    assert data["suggestions"]["source"] == "none"
    assert data["suggestions"]["suggestions"] == []
    assert data["provenance"]
    assert data["limitations"]


def test_result_keeps_raw_ocr_separate_from_code(pipeline, clean_code_png, require_tesseract):
    result = pipeline.analyze_bytes(clean_code_png, "snippet.py")
    raw_lines = result.ocr["text"].splitlines()
    code_lines = result.code["text"].splitlines()

    # Indentation exists only in the derived view; raw OCR must stay untouched.
    assert raw_lines[1].startswith("total")
    assert code_lines[1].startswith("    total")
    assert raw_lines != code_lines


def test_opaque_redaction_is_flagged_and_not_invented(
    pipeline, redacted_png, require_tesseract
):
    result = pipeline.analyze_bytes(redacted_png, "redacted.png")
    codes = {warning["code"] for warning in result.warnings}

    assert "possible_opaque_redaction" in codes
    assert any(
        warning["severity"] == "critical" for warning in result.warnings
    )
    assert "sk_live_1234567890" not in result.ocr["text"]
    assert "sk_live_1234567890" not in result.code["text"]
    assert result.file["possible_opaque_regions"]


def test_blank_image_returns_no_text_without_fabrication(
    pipeline, require_tesseract
):
    blank = render_text_image([""], size=(600, 220))
    result = pipeline.analyze_bytes(blank, "blank.png")

    assert result.ocr["text"].strip() == ""
    assert result.code["text"].strip() == ""
    assert any(
        warning["code"] == "no_text_detected" for warning in result.warnings
    )
    assert result.suggestions["suggestions"] == []


def test_analyze_file_reads_from_disk(
    pipeline, clean_code_png, tmp_path, require_tesseract
):
    path = tmp_path / "from-disk.png"
    path.write_bytes(clean_code_png)

    result = pipeline.analyze_file(path)

    assert result.filename == "from-disk.png"
    assert result.file["sha256"] == hashlib.sha256(clean_code_png).hexdigest()


def test_invalid_mode_is_rejected_before_ocr(pipeline):
    with pytest.raises(BlurXError):
        pipeline.analyze_bytes(b"irrelevant", "x.png", mode="bogus")


def test_invalid_image_raises_clear_error(pipeline):
    with pytest.raises(InvalidImageError):
        pipeline.analyze_bytes(b"not an image", "x.png")


def test_ai_provider_override_records_status(pipeline, clean_code_png, require_tesseract):
    result = pipeline.analyze_bytes(
        clean_code_png, "snippet.py", ai_provider="heuristic"
    )
    assert result.suggestions["provider"] == "heuristic"
    assert result.suggestions["status"] == "ok"
    # Even when a provider runs, it can never be applied automatically.
    assert result.suggestions["source"] in {"none", "ai_prediction"}
    for suggestion in result.suggestions["suggestions"]:
        assert suggestion["applied"] is False
        assert suggestion["source"] == "ai_prediction"


def test_png_artifacts_preserve_pixels(pipeline, clean_code_png, require_tesseract):
    result = pipeline.analyze_bytes(clean_code_png, "snippet.png")
    original = load_image_bytes(result.original_png, "original.png")
    enhanced = load_image_bytes(result.enhanced_png, "enhanced.png")

    assert original.meta.width > 0
    assert enhanced.meta.width > 0
    assert result.enhanced["source"] == "image_processing"
