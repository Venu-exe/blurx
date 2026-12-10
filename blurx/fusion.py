"""Fusion of multiple OCR passes.

A single preprocessing variant can misread a word while another variant gets
it right. Fusion picks the best-scoring pass as the reading-order baseline and
then adopts a line from another pass only when it is both textually similar and
measurably more confident. Adopted lines record how many passes support them
so the UI can show agreement, not just raw Tesseract confidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from .config import FusionSettings
from .logging_setup import get_logger
from .ocr.base import BBox, OcrLine, OcrPass, OcrWord

logger = get_logger("fusion")

_WHITESPACE = re.compile(r"\s+")


@dataclass
class FusedLine:
    text: str
    confidence: float
    bbox: BBox
    words: list[OcrWord]
    support: int = 1
    variant: str = "original"
    engine: str = "tesseract"
    source: str = "ocr"

    @property
    def word_count(self) -> int:
        return len(self.words)


@dataclass
class FusedPage:
    lines: list[FusedLine]
    passes_used: int
    baseline_variant: str
    baseline_psm: int
    mean_confidence: float
    word_count: int
    agreement: float

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines).rstrip()

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def has_text(self) -> bool:
        return bool(self.text.strip())


def normalise_for_match(text: str) -> str:
    return _WHITESPACE.sub(" ", text.strip()).casefold()


def line_similarity(left: str, right: str) -> float:
    left_normal = normalise_for_match(left)
    right_normal = normalise_for_match(right)
    if not left_normal and not right_normal:
        return 1.0
    return SequenceMatcher(None, left_normal, right_normal).ratio()


def _best_match(line: OcrLine, candidates: list[OcrLine], minimum_overlap: float = 0.45):
    best: OcrLine | None = None
    best_key = (0.0, 0.0)
    for candidate in candidates:
        overlap = line.bbox.vertical_overlap(candidate.bbox)
        if overlap < minimum_overlap:
            continue
        similarity = line_similarity(line.text, candidate.text)
        key = (similarity, overlap)
        if key > best_key:
            best_key = key
            best = candidate
    return best, best_key[0]


def _adopt(
    base: OcrLine,
    settings: FusionSettings,
    others: list[OcrPass],
    baseline_engine: str,
) -> FusedLine:
    chosen_text = base.text
    chosen_words = list(base.words)
    chosen_bbox = base.bbox
    chosen_conf = base.confidence
    chosen_variant = base.variant or "original"
    chosen_engine = baseline_engine

    for other in others:
        candidate, similarity = _best_match(base, other.lines)
        if candidate is None or similarity < settings.min_similarity:
            continue
        if candidate.confidence > chosen_conf + settings.confidence_margin:
            chosen_text = candidate.text
            chosen_words = list(candidate.words)
            chosen_bbox = candidate.bbox
            chosen_conf = candidate.confidence
            chosen_variant = other.variant
            chosen_engine = other.engine

    support = 1  # The baseline pass itself always supports its own line.
    for other in others:
        for candidate in other.lines:
            if base.bbox.vertical_overlap(candidate.bbox) < 0.45:
                continue
            if line_similarity(chosen_text, candidate.text) >= settings.agreement_similarity:
                support += 1
                break
    support = max(1, support)

    return FusedLine(
        text=chosen_text,
        confidence=round(chosen_conf, 2),
        bbox=chosen_bbox,
        words=chosen_words,
        support=min(support, len(others) + 1),
        variant=chosen_variant,
        engine=chosen_engine,
    )


def fuse_passes(passes: list[OcrPass], settings: FusionSettings) -> FusedPage:
    usable = [ocr_pass for ocr_pass in passes if ocr_pass.has_textual_content]
    if not usable:
        return FusedPage([], 0, "", 0, 0.0, 0, 0.0)

    ranked = sorted(usable, key=lambda item: item.score, reverse=True)
    baseline = ranked[0]
    others = [ocr_pass for ocr_pass in ranked if ocr_pass is not baseline]

    fused_lines: list[FusedLine] = []
    for line in baseline.lines:
        if not line.text.strip():
            continue
        fused_lines.append(_adopt(line, settings, others, baseline.engine))

    total_chars = 0
    weighted = 0.0
    total_support = 0.0
    for fused_line in fused_lines:
        length = max(1, len(fused_line.text))
        weighted += fused_line.confidence * length
        total_chars += length
        total_support += fused_line.support

    mean_confidence = weighted / total_chars if total_chars else 0.0
    agreement = (total_support / len(fused_lines) / len(usable)) if fused_lines else 0.0
    logger.info(
        "Fused %d passes -> %d lines, conf=%.1f, agreement=%.2f (baseline=%s psm=%d, score=%.1f)",
        len(usable),
        len(fused_lines),
        mean_confidence,
        agreement,
        baseline.variant,
        baseline.psm,
        baseline.score,
    )
    return FusedPage(
        lines=fused_lines,
        passes_used=len(usable),
        baseline_variant=baseline.variant,
        baseline_psm=baseline.psm,
        mean_confidence=round(mean_confidence, 2),
        word_count=sum(line.word_count for line in fused_lines),
        agreement=round(min(1.0, agreement), 3),
    )
