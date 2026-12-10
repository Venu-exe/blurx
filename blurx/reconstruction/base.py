"""Contextual reconstruction interfaces and safety checks.

Reconstruction providers may *propose* replacements for low-confidence OCR
tokens. They can never modify OCR text directly. Every suggestion carries its
provider, a deliberately low confidence, and a rationale, and the pipeline
keeps it in a separate section of the report.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..code_analysis import CodeView, TokenSpan
from ..fusion import FusedPage

MARKER = "\u27e6?\u27e7"  # ⟦?⟧
MAX_REPLACEMENT_LENGTH = 24


@dataclass
class Replacement:
    line_index: int
    start: int
    end: int
    original: str
    replacement: str

    def to_dict(self) -> dict:
        return {
            "line_index": self.line_index,
            "start": self.start,
            "end": self.end,
            "original": self.original,
            "replacement": self.replacement,
        }


@dataclass
class Suggestion:
    provider: str
    confidence: float
    rationale: str
    line_index: int
    original_line: str
    suggested_line: str
    replacements: list[Replacement]
    source: str = "ai_prediction"
    applied: bool = False

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "confidence": round(self.confidence, 3),
            "rationale": self.rationale,
            "line_index": self.line_index,
            "original_line": self.original_line,
            "suggested_line": self.suggested_line,
            "replacements": [item.to_dict() for item in self.replacements],
            "source": self.source,
            "applied": self.applied,
        }


@dataclass
class ReconstructionOutcome:
    provider: str
    status: str  # disabled | ok | unavailable | error
    message: str
    suggestions: list[Suggestion] = field(default_factory=list)
    rejected: int = 0
    duration_ms: float = 0.0
    model: str | None = None

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "status": self.status,
            "message": self.message,
            "suggestions": [item.to_dict() for item in self.suggestions],
            "rejected": self.rejected,
            "duration_ms": round(self.duration_ms, 1),
            "model": self.model,
            "source": "ai_prediction" if self.suggestions else "none",
        }


class ReconstructionProvider(ABC):
    name = "none"
    display_name = "Disabled"
    description = "No contextual reconstruction."
    requires_network = False

    def available(self) -> tuple[bool, str]:
        return True, ""

    @abstractmethod
    def reconstruct(
        self, page: FusedPage, code: CodeView, settings
    ) -> ReconstructionOutcome:  # pragma: no cover - interface
        raise NotImplementedError


def line_spans(code: CodeView) -> dict[int, list[TokenSpan]]:
    grouped: dict[int, list[TokenSpan]] = {}
    for span in code.uncertain_tokens:
        grouped.setdefault(span.line_index, []).append(span)
    for spans in grouped.values():
        spans.sort(key=lambda item: item.start)
    return grouped


def mask_line(line: str, spans: list[TokenSpan]) -> str:
    output: list[str] = []
    cursor = 0
    for span in spans:
        output.append(line[cursor:span.start])
        output.append(MARKER)
        cursor = span.end
    output.append(line[cursor:])
    return "".join(output)


def extract_slots(masked: str, model_output: str) -> list[str] | None:
    """Validate that only marker positions changed and return slot values.

    The model output must preserve every non-marker character, in order. Any
    rewrite of confident text, insertion, deletion or reordering is rejected.
    """
    if not masked:
        return None
    segments = masked.split(MARKER)
    slots = len(segments) - 1
    if slots <= 0:
        return None
    if not model_output.startswith(segments[0]):
        return None
    if any(segment == "" for segment in segments[1:-1]):
        return None

    position = len(segments[0])
    values: list[str] = []
    for segment in segments[1:-1]:
        found = model_output.find(segment, position)
        if found < 0:
            return None
        values.append(model_output[position:found])
        position = found + len(segment)

    tail = segments[-1]
    if tail:
        if not model_output.endswith(tail):
            return None
        end = len(model_output) - len(tail)
        if end < position:
            return None
        values.append(model_output[position:end])
    else:
        values.append(model_output[position:])

    if len(values) != slots:
        return None
    for value in values:
        if not value or len(value) > MAX_REPLACEMENT_LENGTH:
            return None
        if "\n" in value or "\r" in value or MARKER in value:
            return None
        if not value.strip():
            return None
    return values


def build_suggestion(
    *,
    provider: str,
    confidence: float,
    rationale: str,
    line_index: int,
    line: str,
    spans: list[TokenSpan],
    values: list[str],
) -> Suggestion | None:
    if len(spans) != len(values):
        return None
    replacements: list[Replacement] = []
    pieces: list[str] = []
    cursor = 0
    for span, value in zip(spans, values, strict=False):
        if span.start < cursor or span.end > len(line):
            return None
        if line[span.start:span.end] != span.token:
            return None
        pieces.append(line[cursor:span.start])
        pieces.append(value)
        cursor = span.end
        if value != span.token:
            replacements.append(
                Replacement(
                    line_index=line_index,
                    start=span.start,
                    end=span.end,
                    original=span.token,
                    replacement=value,
                )
            )
    pieces.append(line[cursor:])
    if not replacements:
        return None
    return Suggestion(
        provider=provider,
        confidence=confidence,
        rationale=rationale,
        line_index=line_index,
        original_line=line,
        suggested_line="".join(pieces),
        replacements=replacements,
    )


def show_token(text: str) -> str:
    """Render control/invisible characters safely for rationales."""
    return re.sub(r"[\x00-\x1f\x7f]", "?", text)
