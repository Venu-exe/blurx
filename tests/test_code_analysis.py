"""Language detection, layout geometry and transparent normalisation."""

from __future__ import annotations

import pytest

from blurx.code_analysis import (
    CODE_EXTENSIONS,
    build_code_view,
    check_bracket_balance,
    detect_language,
    suggestable_keywords,
)
from blurx.config import CodeSettings


@pytest.mark.parametrize(
    "text,filename,expected",
    [
        ("def add(a, b):\n    return a + b", "sample.py", "python"),
        ("const x = 1;\nfunction go() { return x; }", "app.js", "javascript"),
        ("package main\nfunc main() { fmt.Println(\"hi\") }", "main.go", "go"),
        ("SELECT id, name FROM users WHERE active = 1", "query.sql", "sql"),
        ("#include <stdio.h>\nint main() { printf(\"hi\"); }", "main.c", "c"),
        ("<!doctype html>\n<html><body><div>hi</div></body></html>", "page.html", "html"),
    ],
)
def test_detect_language_common_sources(text, filename, expected):
    guess = detect_language(text, filename)
    assert guess.language == expected
    assert guess.confidence > 0.4
    assert guess.evidence


def test_detect_language_falls_back_to_text():
    guess = detect_language("Just an ordinary sentence about nothing.", "notes.txt")
    assert guess.language == "text"


def test_detect_language_empty_is_text_with_zero_confidence():
    guess = detect_language("   ")
    assert guess.language == "text"
    assert guess.confidence == 0.0


def test_extension_boosts_language_and_is_cited():
    guess = detect_language("print('hello')", "script.py")
    assert guess.language == "python"
    assert any("extension" in reason for reason in guess.evidence)


def test_indentation_is_restored_from_geometry(fused_page_factory):
    page = fused_page_factory(
        [
            ("def f():", 0.02),
            ("return 1", 0.06),
            ("if x:", 0.06),
            ("pass", 0.10),
        ]
    )
    view = build_code_view(page, CodeSettings(), filename="f.py", mode="auto")

    assert view.is_code_like is True
    assert view.indents == [0, 4, 4, 8]
    assert view.text.splitlines()[1] == "    return 1"
    assert view.text.splitlines()[3] == "        pass"
    assert "x-offsets" in view.indent_method
    assert "median glyph width" in view.indent_method


def test_document_mode_does_not_apply_indentation(fused_page_factory):
    page = fused_page_factory([("def f():", 0.02), ("return 1", 0.06)])
    view = build_code_view(page, CodeSettings(), filename="f.py", mode="document")

    assert view.indents == [0, 0]
    assert view.text.splitlines()[1] == "return 1"
    assert "not applied" in view.indent_method


def test_tab_indent_unit_renders_tabs(fused_page_factory):
    page = fused_page_factory([("def f():", 0.02), ("return 1", 0.06)])
    view = build_code_view(
        page,
        CodeSettings(indent_unit="tabs", indent_width=4),
        filename="f.py",
        mode="code",
    )
    assert view.text.splitlines()[1].startswith("\t")


def test_unicode_punctuation_is_normalised_and_logged(fused_page_factory):
    page = fused_page_factory([("def f():", 0.02), ("print(\u2018hi\u2019)", 0.06)])
    raw = page.text
    view = build_code_view(
        page,
        CodeSettings(normalize_unicode_punctuation=True),
        filename="f.py",
        mode="auto",
    )

    assert "\u2018" not in view.text
    assert "'hi'" in view.text
    assert page.text == raw  # the fused OCR text is never mutated
    assert view.normalizations
    change = view.normalizations[0]
    assert change.count >= 1
    assert change.lines
    assert any("normalised" in warning.lower() for warning in view.warnings)


def test_normalisation_can_be_disabled(fused_page_factory):
    page = fused_page_factory([("def f():", 0.02), ("print(\u2018hi\u2019)", 0.06)])
    view = build_code_view(
        page,
        CodeSettings(normalize_unicode_punctuation=False),
        filename="f.py",
        mode="auto",
    )
    assert "\u2018" in view.text
    assert not view.normalizations


def test_low_confidence_tokens_are_exposed(fused_page_factory):
    page = fused_page_factory(
        [("def f():", 0.02), ("return value", 0.06)],
        confidence=40.0,
    )
    view = build_code_view(
        page, CodeSettings(), filename="f.py", mode="auto", uncertainty_threshold=60.0
    )
    assert view.uncertain_tokens
    assert all(token.confidence < 60.0 for token in view.uncertain_tokens)
    assert {token.token for token in view.uncertain_tokens} >= {"def", "return", "value"}


def test_no_text_warns_and_exports_nothing(fused_page_factory):
    view = build_code_view(fused_page_factory([]), CodeSettings(), mode="auto")
    assert view.text == ""
    assert view.extension == ".txt"
    assert any("No text was detected" in warning for warning in view.warnings)


def test_requested_code_mode_on_prose_warns(fused_page_factory):
    page = fused_page_factory([("This is just a sentence in a picture", 0.02)])
    view = build_code_view(page, CodeSettings(), filename="note.txt", mode="code")
    assert view.is_code_like is False
    assert any("Code mode was requested" in warning for warning in view.warnings)


def test_bracket_balance_ignores_strings_and_comments():
    text = 'if (x) {\n  // } not a brace\n  print(")")\n}\n'
    _counts, issues = check_bracket_balance(text, "javascript")
    assert issues == []


def test_bracket_balance_reports_mismatches():
    _counts, issues = check_bracket_balance("def f(:\n    return 1", "python")
    assert issues
    assert any("unclosed" in issue for issue in issues)


def test_code_extension_mapping_is_complete():
    for language, extension in CODE_EXTENSIONS.items():
        assert extension.startswith(".")
    assert CODE_EXTENSIONS["python"] == ".py"
    assert CODE_EXTENSIONS["text"] == ".txt"


def test_suggestable_keywords_only_for_known_languages():
    assert "print" in suggestable_keywords("python")
    assert suggestable_keywords("unknown") == ()
