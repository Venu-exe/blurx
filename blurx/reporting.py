"""Report rendering and artifact export.

The Markdown and JSON reports keep the three evidence classes visibly
separate: image enhancement, OCR extraction, and AI prediction.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config import DISCLAIMER
from .io_utils import safe_stem
from .pipeline import PipelineResult


def _fence(text: str, language: str = "") -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{language}\n{text}\n{ticks}"


def _cell(value: Any) -> str:
    text = str(value).replace("|", "\\|").replace("\n", " ").strip()
    return text or "—"


def download_filename(result: PipelineResult, kind: str) -> str:
    stem = safe_stem(result.filename)
    if kind == "text":
        return f"{stem}.ocr.txt"
    if kind == "code":
        extension = str(result.code.get("extension") or ".txt")
        return f"{stem}.code{extension}"
    if kind == "json":
        return f"{stem}.report.json"
    if kind == "markdown":
        return f"{stem}.report.md"
    if kind == "suggestions":
        return f"{stem}.suggestions.md"
    if kind == "original":
        return f"{stem}.original.png"
    if kind == "enhanced":
        return f"{stem}.enhanced.png"
    return f"{stem}.txt"


def artifact_contents(result: PipelineResult, kind: str) -> bytes:
    if kind == "text":
        return (result.ocr["text"].rstrip("\n") + "\n").encode("utf-8")
    if kind == "code":
        return (result.code["text"].rstrip("\n") + "\n").encode("utf-8")
    if kind == "json":
        return (json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if kind == "markdown":
        return render_markdown(result).encode("utf-8")
    if kind == "suggestions":
        return render_suggestions_markdown(result).encode("utf-8")
    raise KeyError(f"Unknown artifact kind: {kind}")


def write_artifacts(result: PipelineResult, directory: str | Path) -> dict[str, str]:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    stem = safe_stem(result.filename)

    original = target / f"{stem}.original.png"
    enhanced = target / f"{stem}.enhanced.png"
    original.write_bytes(result.original_png)
    enhanced.write_bytes(result.enhanced_png)

    code_extension = str(result.code.get("extension") or ".txt")
    paths = {
        "original": target / f"{stem}.original.png",
        "enhanced": target / f"{stem}.enhanced.png",
        "text": target / f"{stem}.ocr.txt",
        "code": target / f"{stem}.code{code_extension}",
        "json": target / f"{stem}.report.json",
        "markdown": target / f"{stem}.report.md",
    }
    paths["text"].write_text(result.ocr["text"].rstrip("\n") + "\n", encoding="utf-8")
    paths["code"].write_text(result.code["text"].rstrip("\n") + "\n", encoding="utf-8")
    paths["json"].write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    paths["markdown"].write_text(render_markdown(result), encoding="utf-8")
    if result.suggestions.get("suggestions"):
        paths["suggestions"] = target / f"{stem}.suggestions.md"
        paths["suggestions"].write_text(render_suggestions_markdown(result), encoding="utf-8")

    written = {key: str(value) for key, value in paths.items()}
    result.artifacts = written
    return written


def render_suggestions_markdown(result: PipelineResult) -> str:
    outcome = result.suggestions
    suggestions = outcome.get("suggestions", [])
    lines = [
        "# BlurX contextual suggestions",
        "",
        f"File: `{result.filename}`",
        "",
        "> **These are AI/heuristic guesses, not recovered text.** They are derived from "
        "context, not from additional image information, and are never applied to the "
        "OCR output automatically.",
        "",
        f"- Provider: `{outcome.get('provider')}`",
        f"- Status: `{outcome.get('status')}`",
        f"- Model: `{outcome.get('model') or 'n/a'}`",
        f"- Message: {outcome.get('message', '')}",
        f"- Rejected by validator: {outcome.get('rejected', 0)}",
        "",
    ]
    if not suggestions:
        lines.append("_No suggestions were produced._")
        return "\n".join(lines) + "\n"

    for suggestion in suggestions:
        lines.extend(
            [
                f"## Line {int(suggestion['line_index']) + 1} "
                f"(confidence {float(suggestion['confidence']) * 100:.0f}%)",
                "",
                suggestion.get("rationale", ""),
                "",
                "Original OCR line:",
                _fence(suggestion.get("original_line", "")),
                "",
                "Suggested line (guess):",
                _fence(suggestion.get("suggested_line", "")),
                "",
            ]
        )
        replacements = suggestion.get("replacements", [])
        if replacements:
            lines.append("| Original token | Suggested token | Line |")
            lines.append("| --- | --- | --- |")
            for item in replacements:
                lines.append(
                    f"| `{_cell(item.get('original'))}` | `{_cell(item.get('replacement'))}` "
                    f"| {int(item.get('line_index', 0)) + 1} |"
                )
            lines.append("")
    return "\n".join(lines) + "\n"


def render_markdown(result: PipelineResult) -> str:
    data = result.to_dict()
    file_info = data["file"]
    ocr = data["ocr"]
    code = data["code"]
    outcome = data["suggestions"]

    lines: list[str] = [
        f"# BlurX report — {result.filename}",
        "",
        f"Generated {data['created_at']} · BlurX {data['blurx_version']} · "
        f"schema {data['schema_version']}",
        "",
        f"> {DISCLAIMER}",
        "",
        "## Evidence map",
        "",
        "| Stage | Source | Meaning |",
        "| --- | --- | --- |",
        "| Enhanced image | image processing | Deterministic OpenCV transforms; no content invented |",
        "| Extracted text | OCR | Tesseract output fused across preprocessing variants |",
        "| Code view | OCR + layout | OCR text plus geometric indentation and logged normalisation |",
        "| Suggestions | AI heuristic / local LLM | Guesses based on context; never auto-applied |",
        "",
        "## Summary",
        "",
        f"- **Image:** {file_info['width']}×{file_info['height']} "
        f"{file_info['format']} ({file_info['size_bytes']:,} bytes)",
        f"- **Mode:** {data['mode']}",
        f"- **OCR confidence:** {ocr['confidence']:.1f}% "
        f"(mean over {ocr['line_count']} line(s), {ocr['word_count']} word(s))",
        f"- **Variant agreement:** {ocr['agreement'] * 100:.0f}% "
        f"across {ocr['passes_used']} usable pass(es)",
        f"- **Detected language:** {code['language']} "
        f"({code['language_confidence'] * 100:.0f}% confidence)",
        f"- **AI provider:** {outcome['provider']} ({outcome['status']})",
        f"- **SHA-256:** `{file_info.get('sha256', '')}`",
        "",
    ]

    warnings = data.get("warnings", [])
    lines.append("## Warnings")
    lines.append("")
    if warnings:
        for warning in warnings:
            lines.append(f"- **{warning['severity'].upper()}** — {warning['message']}")
    else:
        lines.append("- No warnings.")
    lines.append("")

    lines.extend(
        [
            "## Extracted text (OCR)",
            "",
            "This is the fused OCR output. It is not AI-generated.",
            "",
            _fence(ocr["text"] if ocr["text"] else "(no text detected)", "text"),
            "",
            f"## Code view ({code['language']}, OCR + layout geometry)",
            "",
            "Indentation is estimated from word positions; punctuation normalisations "
            "are listed below. The raw OCR text above remains unchanged.",
            "",
            _fence(code["text"] if code["text"] else "(no text detected)", "text"),
            "",
            "### Layout",
            "",
            f"- Indent unit: `{code['indent_unit']}`, width `{code['indent_width']}`",
            f"- Method: {code['indent_method']}",
            f"- Code-like content: `{code['is_code_like']}`",
            f"- Language evidence: {', '.join(code['language_evidence']) or '—'}",
            "",
        ]
    )

    normalizations = code.get("normalizations", [])
    if normalizations:
        lines.extend(
            [
                "### Normalisation log",
                "",
                "| Original | Replacement | Count | Lines |",
                "| --- | --- | --- | --- |",
            ]
        )
        for item in normalizations:
            lines.append(
                f"| `{_cell(item['original'])}` | `{_cell(item['replacement'])}` "
                f"| {item['count']} | {', '.join(str(v) for v in item['lines'][:10])} |"
            )
        lines.append("")

    uncertain = code.get("uncertain_tokens", [])
    if uncertain:
        lines.extend(
            [
                "### Tokens for manual review",
                "",
                "Tokens below the confidence threshold, plus tokens that a structural "
                "symbol check flagged as likely OCR confusions. Flagged text is **not** "
                "rewritten; verify it against the image.",
                "",
                "| Line | Token | Confidence | Reason |",
                "| --- | --- | --- | --- |",
            ]
        )
        for item in uncertain[:40]:
            reasons = "; ".join(item.get("reasons") or [])
            if not reasons and item.get("suspicious"):
                reasons = "flagged by structural check"
            lines.append(
                f"| {int(item['line_index']) + 1} | `{_cell(item['token'])}` "
                f"| {float(item['confidence']):.0f}% | {_cell(reasons) or '—'} |"
            )
        if len(uncertain) > 40:
            lines.append(f"| … | {len(uncertain) - 40} more | | |")
        lines.append("")

    lines.extend(["## AI suggestions (guesses, not recovered text)", ""])
    if not outcome.get("suggestions"):
        lines.append(
            f"No suggestions. Provider `{outcome['provider']}` status: "
            f"`{outcome['status']}` — {outcome.get('message', '')}"
        )
        lines.append("")
    else:
        lines.append(
            "> The lines below were **not** extracted from image pixels. They are "
            "contextual predictions and must be independently verified."
        )
        lines.append("")
        for suggestion in outcome["suggestions"]:
            lines.append(
                f"### Line {int(suggestion['line_index']) + 1} — "
                f"confidence {float(suggestion['confidence']) * 100:.0f}%"
            )
            lines.append("")
            lines.append(suggestion.get("rationale", ""))
            lines.append("")
            lines.append("Original OCR:")
            lines.append(_fence(suggestion.get("original_line", "")))
            lines.append("")
            lines.append("Suggested (guess):")
            lines.append(_fence(suggestion.get("suggested_line", "")))
            lines.append("")

    lines.extend(
        [
            "## OCR passes",
            "",
            "| Variant | PSM | Score | Mean conf | Words | Lines | Time (ms) | Error |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for item in data.get("passes", []):
        lines.append(
            f"| {_cell(item['variant'])} | {item['psm']} | {item['score']} "
            f"| {item['mean_confidence']} | {item['word_count']} | {item['line_count']} "
            f"| {item['duration_ms']} | {_cell(item['error'] or '')} |"
        )
    lines.append("")

    lines.extend(
        [
            "## Limitations",
            "",
            *[f"- {item}" for item in data.get("limitations", [])],
            "",
            "## Provenance",
            "",
            *[
                f"- **{key.replace('_', ' ').title()}:** {value}"
                for key, value in data.get("provenance", {}).items()
            ],
            "",
            f"_Generated by BlurX {data['blurx_version']}._",
            "",
        ]
    )
    return "\n".join(lines)
