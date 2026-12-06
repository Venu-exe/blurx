"""Local, deterministic contextual suggestions.

This provider is intentionally modest: it only repairs low-confidence tokens
that are one near-miss away from a known keyword or builtin of the detected
language. It does not use the network and it never rewrites confident text.
"""

from __future__ import annotations

import difflib
import re
import time
from collections import Counter

from ..code_analysis import suggestable_keywords
from ..config import AISettings
from ..fusion import FusedPage
from .base import (
    ReconstructionOutcome,
    ReconstructionProvider,
    Suggestion,
    build_suggestion,
    line_spans,
    show_token,
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONFUSIONS = str.maketrans({"0": "o", "1": "l", "5": "s", "8": "b", "|": "l"})


class HeuristicProvider(ReconstructionProvider):
    name = "heuristic"
    display_name = "Local heuristics"
    description = (
        "Suggests nearby language keywords for low-confidence tokens using "
        "edit distance. Fully offline; never edits OCR text."
    )

    def reconstruct(
        self, page: FusedPage, code, settings: AISettings
    ) -> ReconstructionOutcome:
        started = time.perf_counter()
        language = code.language
        if language == "text":
            return ReconstructionOutcome(
                provider=self.name,
                status="ok",
                message="No source language detected; heuristic code suggestions are not applicable.",
                duration_ms=(time.perf_counter() - started) * 1000,
            )
        keywords = suggestable_keywords(language)
        if not keywords:
            return ReconstructionOutcome(
                provider=self.name,
                status="ok",
                message="No keyword table available for this language.",
                duration_ms=(time.perf_counter() - started) * 1000,
            )

        lines = code.text.splitlines()
        grouped = line_spans(code)
        token_frequency = Counter(
            match for match in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", code.text)
        )
        suggestions: list[Suggestion] = []

        for line_index in sorted(grouped):
            if line_index >= len(lines):
                continue
            line = lines[line_index]
            spans = grouped[line_index]
            aligned_values: list[str] = []
            aligned_spans = []
            reasons: list[str] = []
            for span in spans:
                token = span.token
                if not _IDENTIFIER.match(token):
                    continue
                if token in keywords:
                    continue
                if token_frequency.get(token, 0) > 1:
                    # A token used consistently is probably a real identifier.
                    continue
                candidate = self._best_candidate(token, keywords)
                if candidate is None:
                    continue
                target, ratio = candidate
                aligned_spans.append(span)
                aligned_values.append(target)
                reasons.append(
                    f"'{show_token(token)}' (conf {span.confidence:.0f}%) is close to "
                    f"'{show_token(target)}' (similarity {ratio:.2f})"
                )
            if not aligned_values:
                continue
            confidence = min(0.55, 0.30 + 0.20 * len(aligned_values))
            suggestion = build_suggestion(
                provider=self.name,
                confidence=confidence,
                rationale=(
                    "Offline heuristic guess, not recovered text: "
                    + "; ".join(reasons)
                ),
                line_index=line_index,
                line=line,
                spans=aligned_spans,
                values=aligned_values,
            )
            if suggestion is None:
                continue
            suggestions.append(suggestion)
            if len(suggestions) >= settings.max_suggestions:
                break

        message = (
            f"Generated {len(suggestions)} low-confidence keyword suggestion(s)."
            if suggestions
            else "No low-confidence token was close enough to a known keyword."
        )
        return ReconstructionOutcome(
            provider=self.name,
            status="ok",
            message=message,
            suggestions=suggestions,
            duration_ms=(time.perf_counter() - started) * 1000,
        )

    @staticmethod
    def _best_candidate(
        token: str, keywords: tuple[str, ...]
    ) -> tuple[str, float] | None:
        token_lower = token.lower()
        for source in (token, token.translate(_CONFUSIONS)):
            if len(source) < 3:
                continue
            matches = difflib.get_close_matches(source, keywords, n=1, cutoff=0.72)
            if not matches:
                continue
            candidate = matches[0]
            if candidate == token:
                continue
            if candidate.lower() == token_lower:
                continue
            if token[0].isupper() and candidate[0].islower():
                # Likely a class/type identifier, not a builtin.
                continue
            ratio = difflib.SequenceMatcher(None, source, candidate).ratio()
            if ratio < 0.72:
                continue
            if len(source) <= 4 and ratio < 0.8:
                continue
            return candidate, ratio
        return None
