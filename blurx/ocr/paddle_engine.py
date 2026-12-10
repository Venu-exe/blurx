"""Optional PaddleOCR backend.

PaddleOCR is **not** a core dependency: installing BlurX never pulls it in.
Install the extra and select the backend explicitly:

    pip install "blurx[paddle]"
    blurx analyze screenshot.png --ocr-backends tesseract,paddle

The adapter is intentionally conservative. It reads the documented PaddleOCR
2.x result shape and also understands the newer dictionary result shape when
one is available. Unknown shapes raise a clear :class:`OcrError` instead of
silently returning no text.

PaddleOCR may download model weights on first use, so it is not a fully
offline backend until those weights are present locally.
"""

from __future__ import annotations

import time
from statistics import median

import cv2
import numpy as np

from ..config import OCRSettings
from ..errors import OcrError, OcrUnavailableError
from ..logging_setup import get_logger
from .base import BBox, OcrEngine, OcrLine, OcrPass, OcrWord

logger = get_logger("ocr.paddle")


def _load_paddleocr():
    """Import PaddleOCR lazily so the core install stays light."""
    try:
        from paddleocr import PaddleOCR  # type: ignore import-not-found
    except ImportError as exc:  # pragma: no cover - depends on install extra
        raise OcrUnavailableError(
            "PaddleOCR is not installed.",
            hint=(
                "Install the optional backend with: pip install 'blurx[paddle]'. "
                "Tesseract remains the default."
            ),
        ) from exc
    return PaddleOCR


def paddle_version() -> str:
    try:
        import paddleocr  # type: ignore import-not-found

        return str(getattr(paddleocr, "__version__", ""))
    except ImportError:  # pragma: no cover - depends on install extra
        return ""


def _as_bgr(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.ndim == 3 and image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return image


def _box_bounds(box) -> tuple[float, float, float, float] | None:
    try:
        points = np.asarray(box, dtype=float).reshape(-1, 2)
    except (TypeError, ValueError):
        return None
    if points.size == 0:
        return None
    left, top = points.min(axis=0)
    right, bottom = points.max(axis=0)
    if right <= left or bottom <= top:
        return None
    return float(left), float(top), float(right), float(bottom)


def _rows_from_result(raw) -> list[tuple[object, str, float]]:
    """Normalise PaddleOCR's per-line output across common result shapes."""
    rows: list[tuple[object, str, float]] = []

    if raw is None:
        return rows
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return rows

    # PaddleOCR 2.x wraps everything in one list: [[ [box, (text, score)], ... ]].
    if len(raw) == 1 and isinstance(raw[0], list) and raw[0] and not isinstance(raw[0][0], (int, float)):
        candidate = raw[0]
        if all(isinstance(item, (list, tuple)) and len(item) == 2 for item in candidate):
            raw = candidate

    for item in raw:
        if item is None:
            continue
        if isinstance(item, dict):
            texts = item.get("rec_texts") or item.get("texts") or []
            scores = item.get("rec_scores") or item.get("scores") or []
            boxes = item.get("rec_polys") or item.get("dt_polys") or item.get("boxes") or []
            for index, text in enumerate(texts):
                score = float(scores[index]) if index < len(scores) else 0.0
                box = boxes[index] if index < len(boxes) else None
                rows.append((box, str(text), score))
            continue
        # Some 3.x result objects expose a JSON payload.
        payload = getattr(item, "json", None)
        if isinstance(payload, dict):
            rows.extend(_rows_from_result(payload))
            continue
        if isinstance(item, (list, tuple)) and len(item) == 2:
            box, value = item
            if isinstance(value, (list, tuple)) and value:
                text = str(value[0])
                try:
                    score = float(value[1])
                except (IndexError, TypeError, ValueError):
                    score = 0.0
                rows.append((box, text, score))
                continue
        if isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[1], (list, tuple)):
            rows.append((item[0], str(item[1][0]), float(item[1][1])))
    return rows


def _rows_to_lines(
    rows: list[tuple[object, str, float]], width: int, height: int
) -> list[OcrLine]:
    words: list[OcrWord] = []
    for box, text, score in rows:
        if not text.strip():
            continue
        bounds = _box_bounds(box)
        if bounds is None:
            continue
        left, top, right, bottom = bounds
        words.append(
            OcrWord(
                text=text.strip(),
                confidence=max(0.0, min(100.0, score * 100.0)),
                bbox=BBox(
                    x=left / width,
                    y=top / height,
                    width=(right - left) / width,
                    height=(bottom - top) / height,
                ),
                source="ocr",
            )
        )
    if not words:
        return []

    words.sort(key=lambda word: (word.bbox.y + word.bbox.height / 2.0, word.bbox.x))
    heights = [word.bbox.height for word in words if word.bbox.height > 0]
    tolerance = (median(heights) if heights else 0.01) * 0.6

    groups: list[list[OcrWord]] = []
    for word in words:
        center = word.bbox.y + word.bbox.height / 2.0
        if groups:
            previous = groups[-1]
            previous_center = sum(
                item.bbox.y + item.bbox.height / 2.0 for item in previous
            ) / len(previous)
            if abs(center - previous_center) <= tolerance:
                previous.append(word)
                continue
        groups.append([word])

    lines: list[OcrLine] = []
    for group in groups:
        ordered = sorted(group, key=lambda word: word.bbox.x)
        text = " ".join(word.text for word in ordered)
        total_chars = sum(max(1, len(word.text)) for word in ordered)
        confidence = sum(
            word.confidence * max(1, len(word.text)) for word in ordered
        ) / total_chars
        left = min(word.bbox.x for word in ordered)
        top = min(word.bbox.y for word in ordered)
        right = max(word.bbox.right for word in ordered)
        bottom = max(word.bbox.bottom for word in ordered)
        lines.append(
            OcrLine(
                text=text,
                confidence=round(confidence, 2),
                bbox=BBox(left, top, right - left, bottom - top),
                words=ordered,
                source="ocr",
            )
        )
    return lines


class PaddleEngine(OcrEngine):
    name = "paddle"
    supports_psm = False

    def __init__(self, settings: OCRSettings):
        self.settings = settings
        PaddleOCR = _load_paddleocr()
        options = {
            "lang": settings.paddle_lang,
            "use_angle_cls": True,
            "show_log": False,
        }
        try:
            self._engine = PaddleOCR(**options)
        except TypeError:
            # Newer releases dropped show_log / use_angle_cls.
            options.pop("show_log", None)
            options.pop("use_angle_cls", None)
            try:
                self._engine = PaddleOCR(**options)
            except Exception as exc:  # pragma: no cover - model/runtime failure
                raise OcrUnavailableError(
                    "PaddleOCR could not start.",
                    hint="Check the PaddleOCR install and its model cache.",
                    details={"error": str(exc)},
                ) from exc
        except Exception as exc:  # pragma: no cover - model/runtime failure
            raise OcrUnavailableError(
                "PaddleOCR could not start.",
                hint="Check the PaddleOCR install and its model cache.",
                details={"error": str(exc)},
            ) from exc

    @property
    def version(self) -> str:
        return paddle_version()

    def run(self, image: np.ndarray, variant: str, psm: int) -> OcrPass:
        height, width = image.shape[:2]
        prepared = _as_bgr(image)
        started = time.perf_counter()
        try:
            try:
                raw = self._engine.ocr(prepared, cls=True)
            except TypeError:
                raw = self._engine.ocr(prepared)
        except Exception as exc:  # pragma: no cover - depends on Paddle runtime
            raise OcrError(
                f"PaddleOCR failed on variant '{variant}': {exc}",
                hint="Try a different preprocessing variant or check the PaddleOCR install.",
            ) from exc

        rows = _rows_from_result(raw)
        if not rows:
            logger.debug("PaddleOCR returned no text for variant=%s", variant)
        lines = _rows_to_lines(rows, width, height)
        for line in lines:
            line.variant = variant
        duration_ms = (time.perf_counter() - started) * 1000.0
        return OcrPass(
            variant=variant,
            psm=0,
            lines=lines,
            image_width=width,
            image_height=height,
            duration_ms=round(duration_ms, 1),
            engine=self.name,
        )
