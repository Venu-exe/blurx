"""Image loading, validation and safe encoding utilities.

Decoding goes through Pillow (hardened against decompression bombs) and the
resulting pixels are exposed as OpenCV BGR arrays. EXIF rotation and
transparency are normalised so downstream stages see a single orientation
and an opaque canvas.
"""

from __future__ import annotations

import base64
import io
import re
import warnings
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import (
    ImageTooLargeError,
    InvalidImageError,
    NoImageContentError,
    UnsupportedFormatError,
)

SUPPORTED_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
}

SUPPORTED_PIL_FORMATS = {
    "PNG",
    "JPEG",
    "MPO",
    "WEBP",
    "BMP",
    "TIFF",
    "GIF",
}

_EXTENSION_FORMATS = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
    ".bmp": "BMP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".gif": "GIF",
}

_MIME_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "WEBP": "image/webp",
    "BMP": "image/bmp",
    "TIFF": "image/tiff",
    "GIF": "image/gif",
}


@dataclass(frozen=True)
class ImageMetadata:
    filename: str
    format: str
    width: int
    height: int
    mode: str
    frames: int
    size_bytes: int

    @property
    def pixels(self) -> int:
        return self.width * self.height

    @property
    def mime_type(self) -> str:
        return _MIME_TYPES.get(self.format, "application/octet-stream")

    def to_dict(self) -> dict:
        return {
            "filename": self.filename,
            "format": self.format,
            "width": self.width,
            "height": self.height,
            "mode": self.mode,
            "frames": self.frames,
            "size_bytes": self.size_bytes,
            "mime_type": self.mime_type,
        }


@dataclass(frozen=True)
class LoadedImage:
    array: np.ndarray
    meta: ImageMetadata
    warnings: tuple[str, ...] = ()

    @property
    def height(self) -> int:
        return int(self.array.shape[0])

    @property
    def width(self) -> int:
        return int(self.array.shape[1])


def _normalise_to_bgr(image: Image.Image) -> np.ndarray:
    if image.mode in {"RGBA", "LA", "PA"} or (
        image.mode == "P" and "transparency" in image.info
    ):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        background.alpha_composite(rgba)
        rgb = background.convert("RGB")
        return cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)

    if image.mode in {"I;16", "I;16B", "I;16L", "I", "F"}:
        array = np.asarray(image)
        array = array.astype(np.float64)
        maximum = float(array.max()) if array.size else 0.0
        if maximum > 255:
            array = array * (255.0 / maximum)
        gray = np.clip(array, 0, 255).astype(np.uint8)
        return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

    rgb = image.convert("RGB")
    return cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)


def load_image_bytes(
    data: bytes,
    filename: str,
    *,
    max_bytes: int | None = None,
    max_pixels: int = 40_000_000,
) -> LoadedImage:
    """Decode bytes into a validated BGR image.

    Raises:
        InvalidImageError: unreadable, empty, or not a supported raster format.
        ImageTooLargeError: exceeds byte or pixel limits.
    """
    if not data:
        raise NoImageContentError("The uploaded file is empty.")
    if max_bytes is not None and len(data) > max_bytes:
        raise ImageTooLargeError(
            f"File is larger than the {max_bytes // (1024 * 1024)} MB limit.",
            hint="Resize or re-compress the image before uploading.",
        )

    warnings_list: list[str] = []
    probe: Image.Image | None = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            probe = Image.open(io.BytesIO(data))
            # Check the header dimensions before decoding any pixels. Pillow's
            # own bomb guard is global and coarse; this enforces the per-instance
            # limit so a small compressed file cannot allocate a huge canvas.
            width, height = probe.size
            if width * height > max_pixels:
                raise ImageTooLargeError(
                    f"Image is {width}x{height} ({width * height:,} pixels), above the "
                    f"{max_pixels:,} pixel limit.",
                    hint="Downscale the image before uploading.",
                )
            probe.load()
    except ImageTooLargeError:
        if probe is not None:
            probe.close()
        raise
    except Image.DecompressionBombError as exc:
        if probe is not None:
            probe.close()
        raise ImageTooLargeError("Image dimensions exceed the decoder safety limit.") from exc
    except Image.DecompressionBombWarning as exc:
        if probe is not None:
            probe.close()
        raise ImageTooLargeError("Image dimensions exceed the decoder safety limit.") from exc
    except UnidentifiedImageError as exc:
        raise InvalidImageError(
            "The file is not a readable image.",
            hint="Supported formats: PNG, JPEG, WebP, BMP, TIFF and GIF.",
        ) from exc
    except OSError as exc:
        raise InvalidImageError(f"The image could not be decoded: {exc}") from exc

    fmt = (probe.format or "").upper()
    if fmt not in SUPPORTED_PIL_FORMATS:
        probe.close()
        raise UnsupportedFormatError(
            f"Unsupported image format: {fmt or 'unknown'}.",
            hint="Supported formats: PNG, JPEG, WebP, BMP, TIFF and GIF.",
        )

    width, height = probe.size
    if width < 2 or height < 2:
        probe.close()
        raise NoImageContentError("The image has no usable content (dimensions too small).")

    suffix = Path(filename or "").suffix.lower()
    expected = _EXTENSION_FORMATS.get(suffix)
    if suffix and suffix not in SUPPORTED_EXTENSIONS:
        warnings_list.append(
            f"File extension '{suffix}' is unusual; content was detected as {fmt}."
        )
    elif expected and expected != fmt and not (expected == "JPEG" and fmt == "MPO"):
        warnings_list.append(
            f"File extension suggests {expected} but the content is {fmt}; using {fmt}."
        )

    frames = int(getattr(probe, "n_frames", 1) or 1)
    probe_mode = probe.mode
    if frames > 1:
        warnings_list.append(
            f"Multi-frame image ({frames} frames); only the first frame is analysed."
        )

    try:
        oriented = ImageOps.exif_transpose(probe)
        array = _normalise_to_bgr(oriented)
    except Exception as exc:  # pragma: no cover - exotic decoder failures
        raise InvalidImageError(f"Failed to normalise image pixels: {exc}") from exc
    finally:
        probe.close()

    if array.size == 0:
        raise NoImageContentError("The image contains no pixels.")

    meta = ImageMetadata(
        filename=filename or "image",
        format=fmt,
        width=int(array.shape[1]),
        height=int(array.shape[0]),
        mode=probe_mode,
        frames=frames,
        size_bytes=len(data),
    )
    return LoadedImage(array=array, meta=meta, warnings=tuple(warnings_list))


def load_image_path(
    path: str | Path,
    *,
    max_bytes: int | None = None,
    max_pixels: int = 40_000_000,
) -> LoadedImage:
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InvalidImageError(f"Cannot read image '{path}': {exc}") from exc
    return load_image_bytes(data, path.name, max_bytes=max_bytes, max_pixels=max_pixels)


def encode_png(array: np.ndarray) -> bytes:
    success, buffer = cv2.imencode(".png", array)
    if not success:  # pragma: no cover - OpenCV should always encode BGR
        raise InvalidImageError("Failed to encode the processed image as PNG.")
    return buffer.tobytes()


def save_png(path: str | Path, array: np.ndarray) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(encode_png(array))
    return destination


def png_data_url(array: np.ndarray) -> str:
    return "data:image/png;base64," + base64.b64encode(encode_png(array)).decode("ascii")


def safe_stem(filename: str, fallback: str = "image") -> str:
    stem = Path(filename or "").stem
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip(".-_")
    return (stem or fallback)[:80]


def safe_filename(filename: str, fallback: str = "image") -> str:
    name = Path(filename or "").name
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-_")
    return (name or fallback)[:120]


def format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"
