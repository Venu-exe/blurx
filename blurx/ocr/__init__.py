"""OCR backends and data model.

Tesseract is the default. PaddleOCR is an optional extra and is imported
lazily, so a plain ``pip install blurx`` never needs it.
"""

from __future__ import annotations

from ..config import OCRSettings
from ..errors import ConfigurationError
from .base import BBox, OcrEngine, OcrLine, OcrPass, OcrWord


def create_engine(name: str, settings: OCRSettings) -> OcrEngine:
    """Build an OCR backend by name.

    Raises ``ConfigurationError`` for an unknown name and
    ``OcrUnavailableError`` when the backend is not installed or cannot start.
    """
    backend = (name or "").strip().lower()
    if backend == "tesseract":
        from .tesseract_engine import TesseractEngine

        return TesseractEngine(settings)
    if backend == "paddle":
        from .paddle_engine import PaddleEngine

        return PaddleEngine(settings)
    raise ConfigurationError(
        f"Unknown OCR backend '{name}'.",
        hint="Choose tesseract or paddle (install paddle with pip install 'blurx[paddle]').",
    )


def backend_statuses(settings: OCRSettings) -> list[dict[str, object]]:
    """Describe configured backends without importing heavy optional packages."""
    statuses: list[dict[str, object]] = []
    for name in settings.backends:
        if name == "tesseract":
            from .tesseract_engine import installation_report

            report = installation_report(settings.tesseract_cmd or None)
            statuses.append(
                {
                    "name": "tesseract",
                    "available": bool(report["available"]),
                    "version": report.get("version"),
                    "detail": report.get("error") or "local binary",
                }
            )
        elif name == "paddle":
            try:
                from .paddle_engine import paddle_version

                version = paddle_version()
                available = bool(version)
                detail = "installed" if available else "not installed"
            except Exception:  # pragma: no cover - import diagnostics
                version = None
                available = False
                detail = "not installed"
            statuses.append(
                {
                    "name": "paddle",
                    "available": available,
                    "version": version,
                    "detail": detail,
                }
            )
    return statuses


__all__ = [
    "BBox",
    "OcrEngine",
    "OcrLine",
    "OcrPass",
    "OcrWord",
    "backend_statuses",
    "create_engine",
]
