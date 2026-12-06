"""Deterministic image enhancement variants."""

from __future__ import annotations

import numpy as np
import pytest

from blurx.config import PreprocessSettings
from blurx.preprocessing import (
    apply_deblur,
    binarize_adaptive,
    binarize_otsu,
    build_preview,
    build_variants,
    estimate_skew_angle,
    motion_blur_kernel,
    rotate_bound,
    to_gray,
    unsharp_mask,
    upscale,
    wiener_deconvolution,
)


def _text_like_image(width: int = 220, height: int = 80) -> np.ndarray:
    image = np.full((height, width, 3), 255, dtype=np.uint8)
    image[20:30, 20:200] = 0
    image[45:55, 20:120] = 0
    return image


def test_to_gray_handles_rgb_and_alpha():
    rgb = np.zeros((4, 4, 3), dtype=np.uint8)
    rgba = np.zeros((4, 4, 4), dtype=np.uint8)
    rgba[..., 3] = 255
    assert to_gray(rgb).shape == (4, 4)
    assert to_gray(rgba).shape == (4, 4)


def test_build_variants_is_bounded_and_always_starts_with_original():
    settings = PreprocessSettings(max_variants=4, upscale_factor=1.0)
    variants = build_variants(_text_like_image(), settings)

    assert 1 <= len(variants) <= 4
    assert variants[0].name == "original"
    assert variants[0].kind == "original"
    assert all(variant.image.ndim == 2 for variant in variants)
    assert all(variant.description for variant in variants)


def test_build_variants_includes_native_resolution_when_upscaling():
    settings = PreprocessSettings(upscale_factor=2.0, max_variants=6)
    variants = build_variants(_text_like_image(width=600, height=300), settings)
    names = [variant.name for variant in variants]

    # Upscaling can erase thin glyphs, so the native-resolution scan is offered too.
    assert names[0] == "native"
    assert "original" in names
    assert max(variant.image.shape[0] for variant in variants) > 300


def test_upscale_respects_max_dimension():
    gray = np.zeros((100, 200), dtype=np.uint8)
    resized, scale = upscale(gray, 4.0, max_dimension=400)
    assert resized.shape[1] <= 400
    assert scale == pytest.approx(2.0)


def test_upscale_skips_when_factor_is_negligible():
    gray = np.zeros((10, 10), dtype=np.uint8)
    resized, scale = upscale(gray, 1.0, max_dimension=1000)
    assert resized is gray
    assert scale == 1.0


def test_binarizers_return_binary_images():
    gray = _text_like_image().mean(axis=2).astype(np.uint8)
    adaptive = binarize_adaptive(gray, block=31, c=11)
    otsu = binarize_otsu(gray)
    for result in (adaptive, otsu):
        assert result.shape == gray.shape
        assert set(np.unique(result)).issubset({0, 255})


def test_adaptive_block_is_clamped_for_small_images():
    gray = np.full((8, 8), 128, dtype=np.uint8)
    result = binarize_adaptive(gray, block=31, c=11)
    assert result.shape == gray.shape


@pytest.mark.parametrize("method", ["unsharp", "wiener", "richardson_lucy", "none"])
def test_apply_deblur_methods(method):
    gray = _text_like_image().mean(axis=2).astype(np.uint8)
    settings = PreprocessSettings(deblur=method, rl_iterations=2)
    result = apply_deblur(gray, settings)
    assert result.shape == gray.shape
    assert result.dtype == np.uint8


def test_motion_blur_kernel_is_normalised_and_odd_sized():
    kernel = motion_blur_kernel(8, 30)
    assert kernel.shape == (9, 9)
    assert kernel.sum() == pytest.approx(1.0, abs=1e-6)


def test_wiener_deconvolution_preserves_shape():
    gray = _text_like_image().mean(axis=2).astype(np.uint8)
    kernel = motion_blur_kernel(9, 0)
    restored = wiener_deconvolution(gray, kernel, snr=0.01)
    assert restored.shape == gray.shape


def test_unsharp_mask_with_zero_amount_is_identity():
    gray = np.full((5, 5), 30, dtype=np.uint8)
    assert np.array_equal(unsharp_mask(gray, amount=0.0), gray)


def test_estimate_skew_angle_on_blank_image_is_zero():
    assert estimate_skew_angle(np.full((50, 50), 255, dtype=np.uint8)) == 0.0


def test_rotate_bound_grows_canvas():
    image = np.zeros((20, 40, 3), dtype=np.uint8)
    rotated = rotate_bound(image, 10.0)
    assert rotated.shape[0] >= 20
    assert rotated.shape[1] >= 40


def test_build_preview_returns_colour_image_and_description():
    preview = build_preview(_text_like_image(), PreprocessSettings(upscale_factor=1.0))
    assert preview.image.ndim == 3
    assert preview.image.shape[2] == 3
    assert preview.variant == "enhanced_preview"
    assert "CLAHE" in preview.description
