"""Report rendering and artifact export."""

from __future__ import annotations

from pathlib import Path

import pytest

from blurx.config import DISCLAIMER
from blurx.reporting import (
    artifact_contents,
    download_filename,
    render_markdown,
    render_suggestions_markdown,
    write_artifacts,
)


def test_download_filename_uses_language_extension(analyzed_code):
    result = analyzed_code
    assert download_filename(result, "text").endswith(".ocr.txt")
    assert download_filename(result, "code").endswith(".code.py")
    assert download_filename(result, "json").endswith(".report.json")
    assert download_filename(result, "markdown").endswith(".report.md")
    assert download_filename(result, "original").endswith(".original.png")
    assert download_filename(result, "enhanced").endswith(".enhanced.png")


def test_artifact_contents_exports_each_view(analyzed_code):
    result = analyzed_code
    assert "calculate_total" in artifact_contents(result, "text").decode("utf-8")

    code = artifact_contents(result, "code").decode("utf-8")
    assert "calculate_total" in code
    assert "    total = 0" in code

    json_payload = artifact_contents(result, "json").decode("utf-8")
    assert '"schema_version"' in json_payload
    assert '"provenance"' in json_payload

    markdown = artifact_contents(result, "markdown").decode("utf-8")
    assert DISCLAIMER in markdown

    with pytest.raises(KeyError):
        artifact_contents(result, "unknown")


def test_markdown_report_keeps_evidence_classes_separate(analyzed_code):
    markdown = render_markdown(analyzed_code)

    assert "## Evidence map" in markdown
    assert "## Extracted text (OCR)" in markdown
    assert "This is the fused OCR output. It is not AI-generated." in markdown
    assert "## Code view" in markdown
    assert "## AI suggestions (guesses, not recovered text)" in markdown
    assert "## OCR passes" in markdown
    assert "## Limitations" in markdown
    assert "## Provenance" in markdown
    assert "Indentation is estimated" in markdown


def test_suggestions_markdown_explains_absence(analyzed_code):
    markdown = render_suggestions_markdown(analyzed_code)
    assert "AI/heuristic guesses, not recovered text" in markdown
    assert "No suggestions were produced" in markdown


def test_write_artifacts_creates_all_files(analyzed_code, tmp_path: Path):
    written = write_artifacts(analyzed_code, tmp_path)

    assert set(written) >= {"original", "enhanced", "text", "code", "json", "markdown"}
    for kind, location in written.items():
        path = Path(location)
        assert path.is_file(), kind
        assert path.stat().st_size > 0
    assert analyzed_code.artifacts
    assert written["code"].endswith(".code.py")


def test_fenced_markdown_survives_backticks(analyzed_code):
    # The report must not break when OCR output contains fence-like backticks.
    original = analyzed_code.ocr["text"]
    try:
        analyzed_code.ocr["text"] = "code ``` inside"
        markdown = render_markdown(analyzed_code)
        assert "````text" in markdown
    finally:
        analyzed_code.ocr["text"] = original
