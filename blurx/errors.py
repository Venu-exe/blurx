"""Exception hierarchy for BlurX.

Every error carries a stable machine-readable ``code`` and an optional
``hint`` so the CLI, API and UI can explain what went wrong without leaking
internals.
"""

from __future__ import annotations


class BlurXError(Exception):
    """Base class for all expected BlurX failures."""

    code = "blurx_error"
    http_status = 500

    def __init__(self, message: str, *, hint: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict:
        payload: dict = {"code": self.code, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        if self.details:
            payload["details"] = self.details
        return payload


class ConfigurationError(BlurXError):
    code = "configuration_error"
    http_status = 500


class InvalidImageError(BlurXError):
    code = "invalid_image"
    http_status = 400


class UnsupportedFormatError(InvalidImageError):
    code = "unsupported_format"


class ImageTooLargeError(InvalidImageError):
    code = "image_too_large"


class NoImageContentError(InvalidImageError):
    code = "empty_image"


class OcrUnavailableError(BlurXError):
    code = "ocr_unavailable"
    http_status = 503


class OcrTimeoutError(BlurXError):
    code = "ocr_timeout"
    http_status = 504


class OcrError(BlurXError):
    code = "ocr_error"
    http_status = 502


class ProcessingError(BlurXError):
    code = "processing_error"
    http_status = 500


class ProviderError(BlurXError):
    code = "provider_error"
    http_status = 502


class RequestValidationError(BlurXError):
    code = "invalid_request"
    http_status = 400


class AccessDeniedError(BlurXError):
    code = "access_required"
    http_status = 401


class JobNotFoundError(BlurXError):
    code = "job_not_found"
    http_status = 404
