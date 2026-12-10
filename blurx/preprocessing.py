"""Deterministic image enhancement and deblurring for OCR.

Enhancement can only make existing signal easier to read. It never invents
pixels. Each variant is tagged with a description so the report can explain
exactly what was done to the image.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import PreprocessSettings

_BORDER_WHITE = (255, 255, 255)


@dataclass(frozen=True)
class ImageVariant:
    name: str
    image: np.ndarray
    description: str
    kind: str  # original | enhanced | binarized | deblurred

    @property
    def height(self) -> int:
        return int(self.image.shape[0])

    @property
    def width(self) -> int:
        return int(self.image.shape[1])


@dataclass(frozen=True)
class PreviewImage:
    image: np.ndarray
    variant: str
    description: str


def to_gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def estimate_skew_angle(gray: np.ndarray, max_angle: float = 15.0) -> float:
    """Estimate small page rotation in degrees using the text mask.

    Returns 0.0 when there is not enough signal or the angle is implausible.
    """
    if gray.size == 0:
        return 0.0
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if cv2.countNonZero(binary) < max(80, gray.size // 5000):
        return 0.0
    # Limit the point cloud for speed and noise resistance.
    coords = cv2.findNonZero(binary)
    if coords is None or len(coords) < 50:
        return 0.0
    if len(coords) > 50_000:
        step = max(1, len(coords) // 50_000)
        coords = coords[::step]
    angle = float(cv2.minAreaRect(coords)[-1])
    # OpenCV reports an angle in [0, 90); convert to a signed skew.
    if angle > 45.0:
        angle -= 90.0
    if abs(angle) < 0.25 or abs(angle) > max_angle:
        return 0.0
    return angle


def rotate_bound(image: np.ndarray, angle: float) -> np.ndarray:
    height, width = image.shape[:2]
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    cos = abs(matrix[0, 0])
    sin = abs(matrix[0, 1])
    new_width = int(height * sin + width * cos)
    new_height = int(height * cos + width * sin)
    matrix[0, 2] += new_width / 2.0 - center[0]
    matrix[1, 2] += new_height / 2.0 - center[1]
    border = _BORDER_WHITE if image.ndim == 3 else 255
    return cv2.warpAffine(
        image,
        matrix,
        (new_width, new_height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border,
    )


def deskew(image: np.ndarray, angle: float) -> np.ndarray:
    if angle == 0.0:
        return image
    return rotate_bound(image, angle)


def clahe_equalize(gray: np.ndarray, clip: float = 2.2, grid: int = 8) -> np.ndarray:
    grid = max(2, int(grid))
    equalizer = cv2.createCLAHE(clipLimit=clip, tileGridSize=(grid, grid))
    return equalizer.apply(gray)


def denoise(gray: np.ndarray, strength: int = 7) -> np.ndarray:
    return cv2.fastNlMeansDenoising(gray, None, h=float(strength), templateWindowSize=7, searchWindowSize=21)


def unsharp_mask(gray: np.ndarray, amount: float = 1.1, radius: float = 1.2) -> np.ndarray:
    if amount <= 0:
        return gray
    blurred = cv2.GaussianBlur(gray, (0, 0), sigmaX=max(0.1, radius))
    return cv2.addWeighted(gray, 1.0 + amount, blurred, -amount, 0)


def upscale(gray: np.ndarray, factor: float, max_dimension: int) -> tuple[np.ndarray, float]:
    height, width = gray.shape[:2]
    effective = float(factor)
    longest = max(height, width)
    if longest * effective > max_dimension:
        effective = max_dimension / float(longest)
    if effective < 1.05:
        return gray, 1.0
    resized = cv2.resize(
        gray,
        (max(1, round(width * effective)), max(1, round(height * effective))),
        interpolation=cv2.INTER_CUBIC,
    )
    return resized, effective


def binarize_adaptive(gray: np.ndarray, block: int = 31, c: int = 11) -> np.ndarray:
    shortest = min(gray.shape[:2])
    block = min(block, shortest - 1 if shortest % 2 == 0 else shortest)
    if block < 3:
        return gray
    if block % 2 == 0:
        block -= 1
    return cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        block,
        c,
    )


def binarize_otsu(gray: np.ndarray) -> np.ndarray:
    _, result = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return result


def motion_blur_kernel(size: int = 9, angle: float = 0.0) -> np.ndarray:
    size = max(3, int(size) | 1)
    kernel: np.ndarray = np.zeros((size, size), dtype=np.float32)
    center = size // 2
    kernel[center, :] = 1.0
    rotation = cv2.getRotationMatrix2D((center, center), angle, 1.0)
    kernel = cv2.warpAffine(kernel, rotation, (size, size))
    total = float(kernel.sum())
    if total <= 0:
        kernel = np.zeros((size, size), dtype=np.float32)
        kernel[center, :] = 1.0
        total = float(kernel.sum())
    return kernel / total


def wiener_deconvolution(gray: np.ndarray, kernel: np.ndarray, snr: float = 0.008) -> np.ndarray:
    """Frequency-domain Wiener deconvolution with a fixed motion PSF."""
    source = gray.astype(np.float64) / 255.0
    psf = np.zeros_like(source, dtype=np.float64)
    kh, kw = kernel.shape
    psf[:kh, :kw] = kernel
    psf = np.roll(psf, (-(kh // 2), -(kw // 2)), axis=(0, 1))
    psf /= max(float(psf.sum()), 1e-9)
    spectrum = np.fft.fft2(source)
    transfer = np.fft.fft2(psf)
    denominator = np.abs(transfer) ** 2 + max(float(snr), 1e-6)
    restored = np.fft.ifft2(spectrum * np.conj(transfer) / denominator).real
    return np.clip(restored * 255.0, 0, 255).astype(np.uint8)


def richardson_lucy(
    gray: np.ndarray, kernel: np.ndarray, iterations: int = 10
) -> np.ndarray:
    """Richardson-Lucy deconvolution (spatial domain, deterministic)."""
    psf = kernel.astype(np.float64)
    psf /= max(float(psf.sum()), 1e-9)
    flipped = psf[::-1, ::-1]
    observed = np.clip(gray.astype(np.float64) / 255.0, 1e-6, 1.0)
    estimate = observed.copy()
    for _ in range(max(1, int(iterations))):
        convolved = cv2.filter2D(estimate, cv2.CV_64F, psf, borderType=cv2.BORDER_REFLECT)
        relative = observed / np.maximum(convolved, 1e-6)
        correction = cv2.filter2D(relative, cv2.CV_64F, flipped, borderType=cv2.BORDER_REFLECT)
        estimate = np.clip(estimate * correction, 1e-6, 2.0)
    return np.clip(estimate * 255.0, 0, 255).astype(np.uint8)


def apply_deblur(gray: np.ndarray, settings: PreprocessSettings) -> np.ndarray:
    method = settings.deblur
    if method == "none":
        return gray
    if method == "unsharp":
        return unsharp_mask(gray, settings.unsharp_amount, settings.unsharp_radius)
    kernel = motion_blur_kernel(settings.wiener_kernel, settings.wiener_angle)
    if method == "wiener":
        return wiener_deconvolution(gray, kernel, settings.wiener_snr)
    if method == "richardson_lucy":
        return richardson_lucy(gray, kernel, settings.rl_iterations)
    return gray  # validated config makes this unreachable


def _prepare_common(
    gray: np.ndarray, settings: PreprocessSettings
) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Deskew once and return (native, upscaled, skew_angle, effective_upscale)."""
    angle = estimate_skew_angle(gray) if settings.deskew else 0.0
    native = deskew(gray, angle) if angle else gray
    prepared, scale = upscale(native, settings.upscale_factor, settings.max_dimension)
    return native, prepared, angle, scale


def build_variants(image_bgr: np.ndarray, settings: PreprocessSettings) -> list[ImageVariant]:
    """Build an ordered, bounded set of OCR candidates.

    The list always contains the deskewed image at its native resolution. When
    upscaling is active, the upscaled baseline is added too: upscaling helps
    degraded text but can erase thin glyphs such as underscores, so OCR gets
    both scales and fusion decides which reading is better.
    """
    gray = to_gray(image_bgr)
    native, prepared, angle, scale = _prepare_common(gray, settings)
    scale_note = f", {scale:.1f}x upscale" if scale > 1.05 else ""
    deskew_note = f", deskew {angle:+.1f}°" if angle else ""

    variants: list[ImageVariant] = []
    if scale > 1.05:
        variants.append(
            ImageVariant(
                "native",
                native,
                f"Native-resolution grayscale{deskew_note}",
                "original",
            )
        )
    variants.append(
        ImageVariant(
            "original",
            prepared,
            f"Grayscale baseline{deskew_note}{scale_note}",
            "original",
        )
    )

    sharpened = unsharp_mask(prepared, settings.unsharp_amount, settings.unsharp_radius)
    if settings.clahe:
        sharpened = clahe_equalize(sharpened, settings.clahe_clip, settings.clahe_grid)
    variants.append(
        ImageVariant(
            "sharpened",
            sharpened,
            f"Unsharp mask + CLAHE contrast{deskew_note}{scale_note}",
            "enhanced",
        )
    )

    if settings.clahe and len(variants) < settings.max_variants:
        variants.append(
            ImageVariant(
                "contrast",
                clahe_equalize(prepared, settings.clahe_clip, settings.clahe_grid),
                f"CLAHE local contrast{deskew_note}{scale_note}",
                "enhanced",
            )
        )

    if settings.denoise and len(variants) < settings.max_variants:
        cleaned = denoise(prepared, settings.denoise_strength)
        cleaned = unsharp_mask(cleaned, settings.unsharp_amount, settings.unsharp_radius)
        variants.append(
            ImageVariant(
                "denoised",
                cleaned,
                f"Non-local means denoise + unsharp mask{deskew_note}{scale_note}",
                "enhanced",
            )
        )

    if settings.deblur != "none" and len(variants) < settings.max_variants:
        restored = apply_deblur(prepared, settings)
        restored = unsharp_mask(restored, settings.unsharp_amount * 0.6, settings.unsharp_radius)
        variants.append(
            ImageVariant(
                "deblurred",
                restored,
                f"{settings.deblur.replace('_', ' ').title()} deconvolution{deskew_note}{scale_note}",
                "deblurred",
            )
        )

    if len(variants) < settings.max_variants:
        variants.append(
            ImageVariant(
                "adaptive",
                binarize_adaptive(sharpened, settings.adaptive_block, settings.adaptive_c),
                f"Adaptive Gaussian threshold{deskew_note}{scale_note}",
                "binarized",
            )
        )

    if len(variants) < settings.max_variants:
        variants.append(
            ImageVariant(
                "otsu",
                binarize_otsu(clahe_equalize(prepared, settings.clahe_clip, settings.clahe_grid)),
                f"Otsu global threshold{deskew_note}{scale_note}",
                "binarized",
            )
        )

    return variants[: settings.max_variants]


def build_preview(image_bgr: np.ndarray, settings: PreprocessSettings) -> PreviewImage:
    """A readable, colour preview for the UI (never used as OCR truth)."""
    gray = to_gray(image_bgr)
    angle = estimate_skew_angle(gray) if settings.deskew else 0.0
    working = deskew(image_bgr, angle) if angle else image_bgr

    height, width = working.shape[:2]
    scale = min(1.0, 1800.0 / max(height, width))
    if scale < 0.999:
        working = cv2.resize(
            working,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )

    lab = cv2.cvtColor(working, cv2.COLOR_BGR2LAB)
    lightness, channel_a, channel_b = cv2.split(lab)
    lightness = clahe_equalize(
        lightness,
        min(settings.clahe_clip, 2.0),
        settings.clahe_grid,
    )
    preview = cv2.cvtColor(cv2.merge([lightness, channel_a, channel_b]), cv2.COLOR_LAB2BGR)
    blurred = cv2.GaussianBlur(preview, (0, 0), sigmaX=1.0)
    preview = cv2.addWeighted(preview, 1.45, blurred, -0.45, 0)

    notes = ["CLAHE contrast", "unsharp mask"]
    if angle:
        notes.insert(0, f"deskew {angle:+.1f}°")
    return PreviewImage(preview, "enhanced_preview", "Colour preview: " + ", ".join(notes))
