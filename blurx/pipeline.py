"""The BlurX analysis pipeline.

Stages are deliberately separated and individually timed:

1. image validation and normalisation (Pillow / OpenCV)
2. enhancement variants (OpenCV, deterministic)
3. multi-pass OCR (Tesseract by default, optional PaddleOCR)
4. pass fusion (line-level, confidence-aware)
5. code/layout analysis (geometry + transparent normalisation)
6. optional contextual suggestions (never merged)

The returned object keeps OCR text, the derived code view and AI suggestions
in separate fields so no consumer can confuse prediction with extraction.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .code_analysis import build_code_view
from .config import DISCLAIMER, AppSettings, OCRSettings
from .errors import BlurXError, OcrError, OcrUnavailableError, ProviderError
from .fusion import fuse_passes
from .io_utils import LoadedImage, encode_png, load_image_bytes, load_image_path
from .logging_setup import get_logger, job_id_var
from .ocr import create_engine
from .ocr.base import OcrEngine, OcrPass
from .preprocessing import build_preview, build_variants
from .reconstruction import get_provider
from .reconstruction.base import ReconstructionOutcome
from .redaction import detect_opaque_regions

logger = get_logger("pipeline")

SCHEMA_VERSION = "1.0"

LIMITATIONS = [
    "BlurX can only recover information that is still present in the pixels. "
    "Cropped, painted-over, or information-destroying redactions are permanently lost.",
    "Image enhancement, OCR extraction, layout reconstruction and AI suggestions "
    "are separate stages. AI suggestions are guesses and are never applied automatically.",
    "Code indentation is estimated from glyph geometry; it can be off by a few spaces, "
    "especially on low-resolution images.",
    "Unicode punctuation normalisation is logged and the raw OCR text is always retained.",
    "OCR confidence is relative, not a calibrated probability that a line is correct.",
    "OCR of blurred or pixelated text is inherently lossy; verify all output before relying on it.",
    "Deskew corrects small in-plane rotations only; strong perspective, page curvature or "
    "3-D warping is not unwarped and may reduce accuracy.",
]

_PROVENANCE = {
    "original_image": "Uploaded pixels, EXIF-normalised.",
    "enhanced_image": "Deterministic OpenCV transforms for readability; no content created.",
    "extracted_text": "OCR backends (Tesseract by default), fused across preprocessing variants.",
    "code_view": "OCR text plus geometric indentation and logged punctuation normalisation.",
    "ai_suggestions": "Contextual guesses from a local provider; not recovered from pixels; never auto-applied.",
}


@dataclass
class PipelineResult:
    job_id: str
    created_at: str
    mode: str
    file: dict[str, Any]
    enhanced: dict[str, Any]
    ocr: dict[str, Any]
    lines: list[dict[str, Any]]
    code: dict[str, Any]
    suggestions: dict[str, Any]
    passes: list[dict[str, Any]]
    warnings: list[dict[str, str]]
    limitations: list[str]
    timings_ms: dict[str, float]
    settings: dict[str, Any]
    original_png: bytes = field(repr=False)
    enhanced_png: bytes = field(repr=False)
    artifacts: dict[str, str] = field(default_factory=dict)

    def to_dict(self, *, include_artifacts: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "blurx_version": __version__,
            "job_id": self.job_id,
            "created_at": self.created_at,
            "mode": self.mode,
            "file": self.file,
            "enhanced": self.enhanced,
            "ocr": self.ocr,
            "lines": self.lines,
            "code": self.code,
            "suggestions": self.suggestions,
            "passes": self.passes,
            "warnings": self.warnings,
            "limitations": self.limitations,
            "timings_ms": self.timings_ms,
            "settings": self.settings,
            "provenance": _PROVENANCE,
            "disclaimer": DISCLAIMER,
        }
        if include_artifacts:
            payload["artifacts"] = dict(self.artifacts)
        return payload

    @property
    def filename(self) -> str:
        return str(self.file.get("filename", "image"))


class BlurXPipeline:
    def __init__(
        self,
        settings: AppSettings | None = None,
        engines: dict[str, OcrEngine] | None = None,
    ):
        self.settings = settings or AppSettings()
        # ``engines`` lets tests (and embedders) inject fake or pre-built
        # backends without installing PaddleOCR or starting Tesseract.
        self._injected = dict(engines or {})
        self._built: list[OcrEngine] | None = None
        self._built_languages: tuple[str, ...] | None = None

    def engines(self, languages: tuple[str, ...] | None = None) -> list[OcrEngine]:
        """Return the configured backends in configuration order."""
        resolved = tuple(languages) if languages else self.settings.ocr.languages
        if self._injected:
            missing = [name for name in self.settings.ocr.backends if name not in self._injected]
            if missing:
                raise OcrUnavailableError(
                    f"No injected engine for configured backend(s): {', '.join(missing)}.",
                    hint="Pass one engine per name in ocr.backends.",
                )
            return [self._injected[name] for name in self.settings.ocr.backends]
        if self._built is None or self._built_languages != resolved:
            ocr_settings = replace(self.settings.ocr, languages=resolved)
            self._built = [
                create_engine(name, ocr_settings) for name in self.settings.ocr.backends
            ]
            self._built_languages = resolved
        return list(self._built)

    def analyze_file(
        self,
        path: str | Path,
        *,
        mode: str = "auto",
        ai_provider: str | None = None,
        languages: tuple[str, ...] | None = None,
        job_id: str | None = None,
        max_bytes: int | None = None,
    ) -> PipelineResult:
        path = Path(path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise BlurXError(f"Cannot read '{path}': {exc}") from exc
        return self.analyze_bytes(
            data,
            path.name,
            mode=mode,
            ai_provider=ai_provider,
            languages=languages,
            job_id=job_id,
            max_bytes=max_bytes,
        )

    def analyze_bytes(
        self,
        data: bytes,
        filename: str,
        *,
        mode: str = "auto",
        ai_provider: str | None = None,
        languages: tuple[str, ...] | None = None,
        job_id: str | None = None,
        max_bytes: int | None = None,
    ) -> PipelineResult:
        resolved_mode = (mode or "auto").strip().lower()
        if resolved_mode not in {"auto", "code", "document"}:
            raise BlurXError(
                f"Invalid mode '{mode}'. Choose auto, code or document.",
                hint="Mode controls indentation reconstruction only.",
            )

        job = job_id or uuid.uuid4().hex
        token = job_id_var.set(job)
        started = time.perf_counter()
        timings: dict[str, float] = {}
        logger.info("Analysis started: %s (%s bytes, mode=%s)", filename, len(data), resolved_mode)

        try:
            step = time.perf_counter()
            loaded = load_image_bytes(
                data,
                filename,
                max_bytes=max_bytes,
                max_pixels=self.settings.web.max_pixels,
            )
            timings["load"] = (time.perf_counter() - step) * 1000

            step = time.perf_counter()
            opaque_regions = detect_opaque_regions(loaded.array)
            timings["redaction_detection"] = (time.perf_counter() - step) * 1000

            step = time.perf_counter()
            variants = build_variants(loaded.array, self.settings.preprocessing)
            timings["enhancement"] = (time.perf_counter() - step) * 1000

            step = time.perf_counter()
            ocr_languages = tuple(languages) if languages else self.settings.ocr.languages
            ocr_settings = replace(self.settings.ocr, languages=ocr_languages)
            engines = self.engines(ocr_languages)
            passes = self._run_ocr(engines, variants, resolved_mode)
            timings["ocr"] = (time.perf_counter() - step) * 1000

            step = time.perf_counter()
            fused = fuse_passes(passes, self.settings.fusion)
            timings["fusion"] = (time.perf_counter() - step) * 1000

            step = time.perf_counter()
            code_view = build_code_view(
                fused,
                self.settings.code,
                filename=filename,
                mode=resolved_mode,
                uncertainty_threshold=self.settings.ai.uncertainty_threshold,
            )
            timings["code_analysis"] = (time.perf_counter() - step) * 1000

            step = time.perf_counter()
            warnings = self._build_warnings(
                loaded, fused, code_view, passes, opaque_regions, ocr_settings
            )
            outcome = self._reconstruct(
                fused,
                code_view,
                ai_provider=ai_provider,
                warnings=warnings,
            )
            timings["reconstruction"] = (time.perf_counter() - step) * 1000

            step = time.perf_counter()
            preview = None
            try:
                preview = build_preview(loaded.array, self.settings.preprocessing)
                enhanced_png = encode_png(preview.image)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Preview generation failed: %s", exc)
                warnings.append(
                    {
                        "code": "preview_failed",
                        "severity": "warning",
                        "message": f"Enhanced preview could not be generated: {exc}",
                    }
                )
                enhanced_png = encode_png(loaded.array)
            original_png = encode_png(loaded.array)
            timings["export"] = (time.perf_counter() - step) * 1000

            total_ms = (time.perf_counter() - started) * 1000
            timings["total"] = total_ms

            height, width = loaded.array.shape[:2]
            result = PipelineResult(
                job_id=job,
                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                mode=resolved_mode,
                file={
                    **loaded.meta.to_dict(),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "possible_opaque_regions": opaque_regions,
                },
                enhanced={
                    "variant": preview.variant if preview else "original",
                    "description": (
                        preview.description if preview else "Original image (preview unavailable)"
                    ),
                    "source": "image_processing",
                    "width": width,
                    "height": height,
                },
                ocr={
                    "text": fused.text,
                    "confidence": fused.mean_confidence,
                    "agreement": fused.agreement,
                    "line_count": fused.line_count,
                    "word_count": fused.word_count,
                    "passes_used": fused.passes_used,
                    "baseline_variant": fused.baseline_variant,
                    "baseline_psm": fused.baseline_psm,
                    "engine": ", ".join(engine.name for engine in engines),
                    "engines": self._engine_summary(engines, passes),
                    "languages": list(ocr_languages),
                    "source": "ocr",
                },
                lines=[
                    {
                        "text": line.text,
                        "confidence": line.confidence,
                        "support": line.support,
                        "variant": line.variant,
                        "engine": line.engine,
                        "bbox": line.bbox.to_pixels(width, height),
                        "source": "ocr",
                    }
                    for line in fused.lines
                ],
                code=code_view.to_dict(),
                suggestions=outcome.to_dict(),
                passes=[self._pass_summary(item) for item in passes],
                warnings=warnings,
                limitations=list(LIMITATIONS),
                timings_ms={key: round(value, 1) for key, value in timings.items()},
                settings=self._settings_snapshot(resolved_mode, ocr_languages, outcome),
                original_png=original_png,
                enhanced_png=enhanced_png,
            )
            logger.info(
                "Analysis complete: %d lines, conf=%.1f, %d warning(s), %.0fms",
                fused.line_count,
                fused.mean_confidence,
                len(warnings),
                total_ms,
            )
            return result
        finally:
            job_id_var.reset(token)

    def _run_ocr(self, engines: list[OcrEngine], variants, mode: str) -> list[OcrPass]:
        passes: list[OcrPass] = []
        budget = 18
        per_engine_budget = max(6, budget // max(1, len(engines)))
        errors: list[str] = []
        for engine in engines:
            psm_modes = list(self.settings.ocr.psm_modes)
            if not engine.supports_psm:
                psm_modes = [0]
            elif mode == "code":
                preferred = [psm for psm in psm_modes if psm in {4, 6, 7, 13}]
                psm_modes = preferred or [6]
            if not psm_modes:
                psm_modes = [6]

            engine_passes = 0
            for variant in variants:
                for psm in psm_modes:
                    if engine_passes >= per_engine_budget:
                        break
                    try:
                        passes.append(engine.run(variant.image, variant.name, psm))
                        engine_passes += 1
                    except OcrUnavailableError:
                        raise
                    except BlurXError as exc:
                        message = f"{engine.name}: {exc.code}: {exc.message}"
                        errors.append(message)
                        logger.warning(
                            "OCR pass failed (%s, %s, psm %d): %s",
                            engine.name,
                            variant.name,
                            psm,
                            exc.message,
                        )
                        passes.append(
                            OcrPass(
                                variant=variant.name,
                                psm=psm,
                                lines=[],
                                image_width=variant.width,
                                image_height=variant.height,
                                error=message,
                                engine=engine.name,
                            )
                        )
                        engine_passes += 1
                if engine_passes >= per_engine_budget:
                    break

        successful = [item for item in passes if item.error is None]
        if not successful:
            raise OcrError(
                "Every OCR pass failed.",
                hint="Check the OCR backend installation and image dimensions.",
                details={"errors": errors[:4]},
            )
        if not any(item.has_textual_content for item in successful):
            # Dense block segmentation can miss very sparse text; try once more.
            for engine in engines:
                if not engine.supports_psm:
                    continue
                for variant in variants[:2]:
                    if len(passes) >= budget + 2 * len(engines):
                        break
                    try:
                        passes.append(engine.run(variant.image, variant.name, 11))
                    except OcrUnavailableError:
                        raise
                    except BlurXError as exc:
                        errors.append(f"{engine.name}: {exc.code}: {exc.message}")
        return passes

    def _reconstruct(
        self,
        fused,
        code_view,
        *,
        ai_provider: str | None,
        warnings: list[dict[str, str]],
    ) -> ReconstructionOutcome:
        name = (ai_provider or self.settings.ai.provider or "none").strip().lower()
        if name not in {"none", "heuristic", "ollama"}:
            warnings.append(
                {
                    "code": "unknown_provider",
                    "severity": "warning",
                    "message": f"Unknown reconstruction provider '{name}'; using none.",
                }
            )
            name = "none"
        provider = get_provider(name, self.settings.ai)
        if name == "ollama":
            available, detail = provider.available()
            if not available:
                logger.info("Ollama provider unavailable: %s", detail)
                return ReconstructionOutcome(
                    provider=name,
                    status="unavailable",
                    message=detail,
                )
        try:
            outcome = provider.reconstruct(fused, code_view, self.settings.ai)
        except ProviderError as exc:
            logger.warning("Reconstruction provider error: %s", exc.message)
            warnings.append(
                {
                    "code": "provider_error",
                    "severity": "warning",
                    "message": f"Contextual reconstruction failed: {exc.message}",
                }
            )
            return ReconstructionOutcome(
                provider=name,
                status="error",
                message=exc.message,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Unexpected reconstruction failure")
            warnings.append(
                {
                    "code": "provider_error",
                    "severity": "warning",
                    "message": f"Contextual reconstruction failed unexpectedly: {exc}",
                }
            )
            return ReconstructionOutcome(
                provider=name,
                status="error",
                message=str(exc),
            )
        if outcome.rejected:
            warnings.append(
                {
                    "code": "ai_output_rejected",
                    "severity": "info",
                    "message": (
                        f"{outcome.rejected} model response(s) rewrote confident text or "
                        "broke the required structure and were rejected by the validator."
                    ),
                }
            )
        return outcome

    def _build_warnings(
        self,
        loaded: LoadedImage,
        fused,
        code_view,
        passes: list[OcrPass],
        opaque_regions: list[dict],
        ocr_settings: OCRSettings,
    ) -> list[dict[str, str]]:
        warnings: list[dict[str, str]] = []

        def add(code: str, message: str, severity: str = "warning") -> None:
            if not any(item["code"] == code and item["message"] == message for item in warnings):
                warnings.append({"code": code, "severity": severity, "message": message})

        for message in loaded.warnings:
            add("input_warning", message, "info")

        for region in opaque_regions:
            add(
                "possible_opaque_redaction",
                "A large opaque region was detected. Content beneath an opaque redaction "
                "is not present in the pixels and cannot be recovered by enhancement or AI.",
                "critical",
            )
            break

        if not fused.has_text:
            add(
                "no_text_detected",
                "No readable text was found. The image may contain no text, or the text "
                "may be too degraded for OCR.",
                "warning",
            )
        else:
            if fused.mean_confidence < ocr_settings.low_confidence:
                add(
                    "low_confidence",
                    f"Mean OCR confidence is {fused.mean_confidence:.0f}%, below the "
                    f"{ocr_settings.low_confidence:.0f}% review threshold.",
                )
            low_lines = sum(
                1 for line in fused.lines if line.confidence < ocr_settings.low_confidence
            )
            if low_lines:
                add(
                    "low_confidence_lines",
                    f"{low_lines} of {fused.line_count} line(s) are below the confidence "
                    "threshold; verify them manually.",
                    "info",
                )
            if fused.passes_used > 1 and fused.agreement < 0.5:
                add(
                    "pass_disagreement",
                    "Preprocessing variants disagreed on many lines. Compare the raw OCR "
                    "text with the enhanced image before trusting the transcription.",
                )

        failed = [item for item in passes if item.error]
        if failed:
            add(
                "ocr_pass_failures",
                f"{len(failed)} OCR pass(es) failed; results come from the remaining passes. "
                f"First error: {failed[0].error}",
                "info",
            )

        if min(loaded.width, loaded.height) < 120:
            add(
                "low_resolution",
                "The source image is very small. Some character detail may be below the "
                "resolution of the capture and cannot be recovered.",
                "info",
            )

        for message in code_view.warnings:
            severity = "info" if "normalis" in message.lower() else "warning"
            add("code_analysis", message, severity)

        return warnings

    @staticmethod
    def _engine_summary(engines: list[OcrEngine], passes: list[OcrPass]) -> list[dict[str, Any]]:
        summary: list[dict[str, Any]] = []
        for engine in engines:
            engine_passes = [item for item in passes if item.engine == engine.name]
            ok_passes = [item for item in engine_passes if item.error is None]
            summary.append(
                {
                    "name": engine.name,
                    "version": engine.version,
                    "supports_psm": engine.supports_psm,
                    "passes": len(engine_passes),
                    "failed_passes": len(engine_passes) - len(ok_passes),
                    "words": sum(item.word_count for item in ok_passes),
                }
            )
        return summary

    @staticmethod
    def _pass_summary(item: OcrPass) -> dict[str, Any]:
        return {
            "variant": item.variant,
            "psm": item.psm,
            "engine": item.engine,
            "score": round(item.score, 2),
            "mean_confidence": round(item.mean_confidence, 2),
            "word_count": item.word_count,
            "line_count": item.line_count,
            "duration_ms": round(item.duration_ms, 1),
            "error": item.error,
            "text": item.text,
        }

    def _settings_snapshot(
        self, mode: str, languages: tuple[str, ...], outcome: ReconstructionOutcome
    ) -> dict[str, Any]:
        settings = self.settings
        return {
            "mode": mode,
            "preprocessing": {
                "upscale_factor": settings.preprocessing.upscale_factor,
                "max_dimension": settings.preprocessing.max_dimension,
                "denoise": settings.preprocessing.denoise,
                "clahe": settings.preprocessing.clahe,
                "deblur": settings.preprocessing.deblur,
                "deskew": settings.preprocessing.deskew,
                "max_variants": settings.preprocessing.max_variants,
            },
            "ocr": {
                "languages": list(languages),
                "psm_modes": list(settings.ocr.psm_modes),
                "oem": settings.ocr.oem,
                "timeout_seconds": settings.ocr.timeout_seconds,
                "low_confidence": settings.ocr.low_confidence,
                "backends": list(settings.ocr.backends),
            },
            "fusion": {
                "min_similarity": settings.fusion.min_similarity,
                "confidence_margin": settings.fusion.confidence_margin,
            },
            "code": {
                "indent_width": settings.code.indent_width,
                "indent_unit": settings.code.indent_unit,
                "normalize_unicode_punctuation": settings.code.normalize_unicode_punctuation,
            },
            "ai": {
                "requested_provider": settings.ai.provider,
                "provider": outcome.provider,
                "status": outcome.status,
                "model": outcome.model,
                "uncertainty_threshold": settings.ai.uncertainty_threshold,
            },
        }
