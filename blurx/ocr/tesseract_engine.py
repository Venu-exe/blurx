"""Tesseract OCR adapter.

The adapter is deliberately thin: it runs one image/PSM combination, converts
Tesseract's loose word records into the normalised BlurX data model, and keeps
all provenance (variant, PSM, timing, confidence).
"""

from __future__ import annotations

import shutil
import time
from functools import lru_cache
from itertools import pairwise
from statistics import median
from typing import Any

import numpy as np
import pytesseract
from pytesseract import Output

from ..config import OCRSettings
from ..errors import OcrError, OcrTimeoutError, OcrUnavailableError
from ..logging_setup import get_logger
from .base import BBox, OcrEngine, OcrLine, OcrPass, OcrWord

logger = get_logger("ocr.tesseract")


@lru_cache(maxsize=1)
def tesseract_version() -> str:
    return str(pytesseract.get_tesseract_version())


@lru_cache(maxsize=1)
def available_languages() -> tuple[str, ...]:
    try:
        return tuple(sorted(pytesseract.get_languages(config="")))
    except Exception:  # pragma: no cover - depends on local install
        return ()


def _configure_binary(command: str | None) -> None:
    if command:
        pytesseract.pytesseract.tesseract_cmd = command


def installation_report(command: str | None = None) -> dict[str, Any]:
    binary = command or pytesseract.pytesseract.tesseract_cmd or "tesseract"
    resolved = shutil.which(binary)
    report: dict[str, Any] = {
        "available": False,
        "binary": binary,
        "resolved": resolved or "",
        "found_on_path": resolved is not None,
        "version": None,
        "languages": [],
        "error": None,
    }
    if resolved is None:
        report["error"] = f"Tesseract binary not found or not executable: {binary}"
        return report
    previous = pytesseract.pytesseract.tesseract_cmd
    try:
        pytesseract.pytesseract.tesseract_cmd = resolved
        report["version"] = str(pytesseract.get_tesseract_version())
        report["languages"] = sorted(pytesseract.get_languages(config=""))
        report["available"] = True
    except Exception as exc:  # pragma: no cover - local environment issue
        report["error"] = str(exc)
    finally:
        pytesseract.pytesseract.tesseract_cmd = previous
    return report


def ensure_available(languages: tuple[str, ...], command: str | None = None) -> None:
    _configure_binary(command)
    try:
        version = tesseract_version()
    except Exception as exc:
        raise OcrUnavailableError(
            "Tesseract OCR is not available.",
            hint=(
                "Install Tesseract (Arch: 'sudo pacman -S tesseract tesseract-data-eng', "
                "Debian/Ubuntu: 'sudo apt install tesseract-ocr'), or set "
                "BLURX_OCR_TESSERACT_CMD to the binary path."
            ),
        ) from exc
    installed = available_languages()
    if installed:
        missing = [language for language in languages if language not in installed]
        if missing:
            raise OcrUnavailableError(
                f"Missing Tesseract language data: {', '.join(missing)}.",
                hint=(
                    "Install the matching traineddata packages or change "
                    "BLURX_OCR_LANGUAGES. Installed: " + ", ".join(installed)
                ),
                details={"missing": missing, "installed": list(installed)},
            )
    logger.debug("Tesseract %s ready with languages=%s", version, ",".join(languages))


def _join_words(words: list[OcrWord]) -> str:
    if not words:
        return ""
    widths = [
        word.bbox.width / max(1, len(word.text))
        for word in words
        if word.text.strip() and word.bbox.width > 0
    ]
    char_width = median(widths) if widths else 0.01
    char_width = max(char_width, 1e-4)
    pieces = [words[0].text]
    for previous, current in pairwise(words):
        gap = current.bbox.x - previous.bbox.right
        # Ink gaps are wider than the advance width because a punctuation glyph
        # (for example a comma) leaves empty space inside its own cell. A single
        # inter-word space therefore measures roughly 2 char widths of ink gap,
        # so only treat gaps beyond 2.6 widths as multiple spaces.
        if gap <= 0.16 * char_width:
            separator = ""
        elif gap < 2.6 * char_width:
            separator = " "
        else:
            spaces = max(2, round(gap / char_width) - 1)
            separator = " " * min(12, spaces)
        pieces.append(separator)
        pieces.append(current.text)
    return "".join(pieces)


def _parse_records(
    data: dict, image_width: int, image_height: int
) -> list[OcrLine]:
    groups: dict[tuple[int, int, int], list[OcrWord]] = {}
    order: list[tuple[int, int, int]] = []
    count = len(data.get("text", []))
    for index in range(count):
        text = (data["text"][index] or "").strip()
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError):
            confidence = -1.0
        if not text or confidence < 0:
            continue
        left = float(data["left"][index])
        top = float(data["top"][index])
        width = float(data["width"][index])
        height = float(data["height"][index])
        if width <= 0 or height <= 0:
            continue
        key = (
            int(data["block_num"][index]),
            int(data["par_num"][index]),
            int(data["line_num"][index]),
        )
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(
            OcrWord(
                text=text,
                confidence=confidence,
                bbox=BBox(
                    x=left / image_width,
                    y=top / image_height,
                    width=width / image_width,
                    height=height / image_height,
                ),
            )
        )

    lines: list[OcrLine] = []
    for key in order:
        words = sorted(groups[key], key=lambda word: word.bbox.x)
        if not words:
            continue
        text = _join_words(words)
        if not text.strip():
            continue
        total_chars = sum(max(1, len(word.text)) for word in words)
        confidence = sum(word.confidence * max(1, len(word.text)) for word in words) / total_chars
        left = min(word.bbox.x for word in words)
        top = min(word.bbox.y for word in words)
        right = max(word.bbox.right for word in words)
        bottom = max(word.bbox.bottom for word in words)
        lines.append(
            OcrLine(
                text=text,
                confidence=round(confidence, 2),
                bbox=BBox(left, top, right - left, bottom - top),
                words=words,
            )
        )
    return lines


class TesseractEngine(OcrEngine):
    name = "tesseract"
    supports_psm = True

    def __init__(self, settings: OCRSettings):
        self.settings = settings
        _configure_binary(settings.tesseract_cmd or None)
        ensure_available(settings.languages, settings.tesseract_cmd or None)

    @property
    def version(self) -> str:
        return tesseract_version()

    @property
    def language_string(self) -> str:
        return "+".join(self.settings.languages)

    def run(self, image: np.ndarray, variant: str, psm: int) -> OcrPass:
        height, width = image.shape[:2]
        config = (
            f"--oem {self.settings.oem} --psm {psm} "
            "-c preserve_interword_spaces=1"
        )
        started = time.perf_counter()
        try:
            data = pytesseract.image_to_data(
                image,
                lang=self.language_string,
                config=config,
                output_type=Output.DICT,
                timeout=max(1, int(self.settings.timeout_seconds)),
            )
        except RuntimeError as exc:
            message = str(exc)
            if "timeout" in message.lower():
                raise OcrTimeoutError(
                    f"OCR timed out after {self.settings.timeout_seconds:.0f}s.",
                    hint="Try a smaller image or raise BLURX_OCR_TIMEOUT_SECONDS.",
                ) from exc
            raise OcrError(f"Tesseract failed on variant '{variant}' (PSM {psm}): {message}") from exc
        except pytesseract.TesseractNotFoundError as exc:
            raise OcrUnavailableError(
                "Tesseract executable was not found.",
                hint="Install Tesseract or set BLURX_OCR_TESSERACT_CMD.",
            ) from exc
        except pytesseract.TesseractError as exc:
            raise OcrError(
                f"Tesseract error on variant '{variant}' (PSM {psm}): {exc.message if hasattr(exc, 'message') else exc}"
            ) from exc

        lines = _parse_records(data, width, height)
        duration_ms = (time.perf_counter() - started) * 1000.0
        for line in lines:
            line.variant = variant
        logger.debug(
            "OCR variant=%s psm=%s words=%d lines=%d mean_conf=%.1f in %.0fms",
            variant,
            psm,
            sum(line.word_count for line in lines),
            len(lines),
            (sum(line.confidence * max(1, len(line.text)) for line in lines) /
             max(1, sum(max(1, len(line.text)) for line in lines))),
            duration_ms,
        )
        return OcrPass(
            variant=variant,
            psm=psm,
            lines=lines,
            image_width=width,
            image_height=height,
            duration_ms=round(duration_ms, 1),
            engine=self.name,
        )
