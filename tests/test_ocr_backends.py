"""OCR backend interface, selection and per-backend provenance.

These tests never import PaddleOCR: they inject fake engines through the
pipeline's ``engines`` argument and force the optional import to fail when the
install hint is under test.
"""

from __future__ import annotations

import sys

import numpy as np
import pytest

from blurx.config import AppSettings, OCRSettings
from blurx.errors import ConfigurationError, OcrUnavailableError
from blurx.ocr import create_engine
from blurx.ocr.base import BBox, OcrEngine, OcrLine, OcrPass, OcrWord
from blurx.ocr.paddle_engine import _rows_from_result, _rows_to_lines
from blurx.pipeline import BlurXPipeline

from .conftest import render_text_image


class FakeEngine(OcrEngine):
    def __init__(
        self,
        name: str,
        text: str,
        *,
        confidence: float = 88.0,
        supports_psm: bool = True,
        version: str = "9.9",
    ):
        self.name = name
        self._text = text
        self._confidence = confidence
        self.supports_psm = supports_psm
        self._version = version
        self.calls: list[tuple[str, int]] = []

    @property
    def version(self) -> str:
        return self._version

    def run(self, image: np.ndarray, variant: str, psm: int) -> OcrPass:
        height, width = image.shape[:2]
        self.calls.append((variant, psm))
        words = self._text.split()
        lines: list[OcrLine] = []
        for index, word in enumerate(words):
            bbox = BBox(
                x=0.05,
                y=0.1 + index * 0.08,
                width=min(0.8, 0.03 * max(1, len(word))),
                height=0.05,
            )
            lines.append(
                OcrLine(
                    text=word,
                    confidence=self._confidence,
                    bbox=bbox,
                    words=[OcrWord(text=word, confidence=self._confidence, bbox=bbox)],
                    variant=variant,
                )
            )
        return OcrPass(
            variant=variant,
            psm=psm,
            lines=lines,
            image_width=width,
            image_height=height,
            engine=self.name,
        )


def _settings(backends: tuple[str, ...]) -> AppSettings:
    return AppSettings(
        data_dir="/tmp/opencode/blurx-test-data",
        log_level="ERROR",
        ocr=OCRSettings(backends=backends),
    )


def test_two_backends_fuse_with_per_backend_provenance():
    data = render_text_image(["alpha beta gamma"])
    engines = {
        "tesseract": FakeEngine("tesseract", "alpha beta gamma", confidence=91.0),
        "paddle": FakeEngine("paddle", "alpha beta gamma", confidence=80.0),
    }
    pipeline = BlurXPipeline(_settings(("tesseract", "paddle")), engines=engines)

    result = pipeline.analyze_bytes(data, "provenance.png", mode="document")

    assert result.ocr["engine"] == "tesseract, paddle"
    assert [item["name"] for item in result.ocr["engines"]] == ["tesseract", "paddle"]
    assert {item["engine"] for item in result.passes} == {"tesseract", "paddle"}
    assert all(item["engine"] in {"tesseract", "paddle"} for item in result.lines)
    assert result.ocr["passes_used"] >= 2
    assert "alpha" in result.ocr["text"]


def test_backend_without_psm_support_runs_once_per_variant():
    data = render_text_image(["hello world"])
    fake = FakeEngine("paddle", "hello world", supports_psm=False)
    pipeline = BlurXPipeline(_settings(("paddle",)), engines={"paddle": fake})

    result = pipeline.analyze_bytes(data, "one-pass.png", mode="document")

    assert fake.calls, "backend was never called"
    assert {psm for _, psm in fake.calls} == {0}
    assert all(item["psm"] == 0 for item in result.passes)
    assert result.ocr["engines"][0]["supports_psm"] is False


def test_missing_injected_backend_is_reported():
    engines = {"tesseract": FakeEngine("tesseract", "hello")}
    pipeline = BlurXPipeline(_settings(("tesseract", "paddle")), engines=engines)
    with pytest.raises(OcrUnavailableError) as caught:
        pipeline.engines()
    assert "paddle" in caught.value.message


def test_unknown_backend_name_is_rejected():
    with pytest.raises(ConfigurationError):
        OCRSettings(backends=("tesseract", "magic"))


def test_create_engine_is_case_insensitive():
    settings = OCRSettings(languages=("eng",))
    engine = create_engine("TESSERACT", settings)
    assert engine.name == "tesseract"


def test_create_engine_unknown_name_has_hint():
    with pytest.raises(ConfigurationError) as caught:
        create_engine("magic", OCRSettings())
    assert "tesseract or paddle" in (caught.value.hint or "")


def test_paddle_missing_explains_optional_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "paddleocr", None)
    with pytest.raises(OcrUnavailableError) as caught:
        create_engine("paddle", OCRSettings(backends=("paddle",)))
    assert "blurx[paddle]" in (caught.value.hint or "")


def test_paddle_result_shapes_are_normalised():
    # PaddleOCR 2.x wraps one image's lines in an outer list.
    raw = [
        [
            [[[0, 0], [80, 0], [80, 20], [0, 20]], ("hello", 0.97)],
            [[[0, 30], [90, 30], [90, 50], [0, 50]], ("world", 0.91)],
        ]
    ]
    rows = _rows_from_result(raw)
    lines = _rows_to_lines(rows, width=200, height=100)

    assert [line.text for line in lines] == ["hello", "world"]
    assert lines[0].confidence == pytest.approx(97.0)
    assert lines[0].bbox.y == pytest.approx(0.0)


def test_paddle_new_result_dict_is_normalised():
    raw = [
        {
            "rec_texts": ["alpha", "beta"],
            "rec_scores": [0.9, 0.8],
            "rec_polys": [
                [[0, 0], [40, 0], [40, 10], [0, 10]],
                [[0, 20], [30, 20], [30, 30], [0, 30]],
            ],
        }
    ]
    lines = _rows_to_lines(_rows_from_result(raw), width=100, height=100)
    assert [line.text for line in lines] == ["alpha", "beta"]
