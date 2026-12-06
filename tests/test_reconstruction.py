"""Safety and behaviour of contextual reconstruction providers."""

from __future__ import annotations

from types import SimpleNamespace

from blurx.code_analysis import TokenSpan
from blurx.config import AISettings
from blurx.reconstruction import provider_statuses
from blurx.reconstruction.base import (
    MARKER,
    build_suggestion,
    extract_slots,
    line_spans,
    mask_line,
)
from blurx.reconstruction.heuristic import HeuristicProvider


def _span(token: str, start: int, confidence: float = 40.0) -> TokenSpan:
    return TokenSpan(
        line_index=0,
        token=token,
        start=start,
        end=start + len(token),
        confidence=confidence,
    )


def test_mask_line_replaces_only_uncertain_spans():
    line = "x = prlnt(1)"
    masked = mask_line(line, [_span("prlnt", 4)])
    assert masked == f"x = {MARKER}(1)"


def test_extract_slots_accepts_replacement_of_marker_only():
    masked = f"x = {MARKER}(1)"
    assert extract_slots(masked, "x = print(1)") == ["print"]


def test_extract_slots_handles_multiple_markers():
    masked = f"if {MARKER}:\n    {MARKER}(1)"
    # The validator is line-oriented; use a single-line two-slot example.
    masked = f"{MARKER} = {MARKER} + 1"
    assert extract_slots(masked, "total = count + 1") == ["total", "count"]


def test_extract_slots_rejects_confident_text_rewrite():
    masked = f"x = {MARKER}(1)"
    assert extract_slots(masked, "y = print(1)") is None


def test_extract_slots_rejects_newline_and_empty_values():
    masked = f"x = {MARKER}(1)"
    assert extract_slots(masked, "x = pri\nnt(1)") is None
    assert extract_slots(masked, "x = (1)") is None


def test_extract_slots_rejects_marker_left_in_output():
    masked = f"x = {MARKER}(1)"
    assert extract_slots(masked, f"x = {MARKER}(1)") is None


def test_build_suggestion_records_only_changed_tokens():
    line = "x = prlnt(1)"
    suggestion = build_suggestion(
        provider="heuristic",
        confidence=0.5,
        rationale="guess",
        line_index=0,
        line=line,
        spans=[_span("prlnt", 4)],
        values=["print"],
    )

    assert suggestion is not None
    assert suggestion.suggested_line == "x = print(1)"
    assert suggestion.original_line == line
    assert suggestion.applied is False
    assert suggestion.source == "ai_prediction"
    assert len(suggestion.replacements) == 1
    assert suggestion.replacements[0].original == "prlnt"
    assert suggestion.replacements[0].replacement == "print"
    assert suggestion.to_dict()["applied"] is False


def test_build_suggestion_rejects_unchanged_output():
    line = "x = print(1)"
    suggestion = build_suggestion(
        provider="heuristic",
        confidence=0.5,
        rationale="guess",
        line_index=0,
        line=line,
        spans=[_span("print", 4)],
        values=["print"],
    )
    assert suggestion is None


def test_build_suggestion_rejects_misaligned_span():
    line = "x = prlnt(1)"
    suggestion = build_suggestion(
        provider="heuristic",
        confidence=0.5,
        rationale="guess",
        line_index=0,
        line=line,
        spans=[_span("other", 4)],
        values=["print"],
    )
    assert suggestion is None


def test_line_spans_groups_and_sorts_tokens():
    code = SimpleNamespace(
        uncertain_tokens=[
            TokenSpan(0, "bbb", 8, 11, 30.0),
            TokenSpan(0, "aaa", 2, 5, 30.0),
            TokenSpan(1, "ccc", 0, 3, 30.0),
        ]
    )
    grouped = line_spans(code)
    assert [span.token for span in grouped[0]] == ["aaa", "bbb"]
    assert [span.token for span in grouped[1]] == ["ccc"]


def test_heuristic_provider_suggests_nearby_keyword_as_guess_only():
    code = SimpleNamespace(
        language="python",
        text="x = prlnt(1)",
        uncertain_tokens=[_span("prlnt", 4)],
    )
    outcome = HeuristicProvider().reconstruct(code, code, AISettings(provider="heuristic"))

    assert outcome.status == "ok"
    assert outcome.suggestions
    suggestion = outcome.suggestions[0]
    assert suggestion.suggested_line == "x = print(1)"
    assert suggestion.applied is False
    assert "not recovered text" in suggestion.rationale.lower()
    assert suggestion.confidence <= 0.55


def test_heuristic_provider_skips_confident_language_identifiers():
    code = SimpleNamespace(
        language="python",
        text="customer_total = 1\nprint(customer_total)",
        uncertain_tokens=[],
    )
    outcome = HeuristicProvider().reconstruct(code, code, AISettings(provider="heuristic"))
    assert outcome.suggestions == []


def test_heuristic_provider_handles_unknown_language():
    code = SimpleNamespace(language="text", text="hello", uncertain_tokens=[])
    outcome = HeuristicProvider().reconstruct(code, code, AISettings())
    assert outcome.status == "ok"
    assert outcome.suggestions == []


def test_provider_statuses_always_lists_all_three():
    statuses = provider_statuses(AISettings(), check_remote=False)
    names = {item["name"] for item in statuses}
    assert names == {"none", "heuristic", "ollama"}
    assert all("available" in item for item in statuses)
