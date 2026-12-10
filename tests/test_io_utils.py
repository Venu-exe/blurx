"""Image loading, validation and safe filename helpers."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from blurx.errors import (
    ImageTooLargeError,
    InvalidImageError,
    NoImageContentError,
    UnsupportedFormatError,
)
from blurx.io_utils import (
    encode_png,
    format_bytes,
    load_image_bytes,
    load_image_path,
    safe_filename,
    safe_stem,
)


def _png(image: Image.Image, fmt: str = "PNG") -> bytes:
    output = io.BytesIO()
    image.save(output, fmt)
    return output.getvalue()


def test_load_png_returns_bgr_array_and_metadata():
    image = Image.new("RGB", (40, 20), (255, 0, 0))
    data = _png(image)

    loaded = load_image_bytes(data, "sample.png")

    assert loaded.array.shape == (20, 40, 3)
    # Pillow RGB red -> OpenCV BGR blue channel first.
    assert loaded.array[0, 0].tolist() == [0, 0, 255]
    assert loaded.meta.format == "PNG"
    assert loaded.meta.width == 40
    assert loaded.meta.height == 20
    assert loaded.meta.mime_type == "image/png"
    assert loaded.meta.size_bytes == len(data)


def test_transparency_is_composited_on_white():
    image = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    loaded = load_image_bytes(_png(image), "clear.png")
    assert loaded.array[0, 0].tolist() == [255, 255, 255]


def test_multi_frame_gif_warns_and_uses_first_frame():
    frames = [Image.new("RGB", (12, 12), colour) for colour in ("red", "blue")]
    output = io.BytesIO()
    frames[0].save(output, "GIF", save_all=True, append_images=frames[1:])

    loaded = load_image_bytes(output.getvalue(), "anim.gif")

    assert loaded.meta.frames == 2
    assert any("Multi-frame" in warning for warning in loaded.warnings)


def test_extension_mismatch_is_reported_as_warning():
    loaded = load_image_bytes(_png(Image.new("RGB", (8, 8))), "actually-jpeg.jpg")
    assert any("extension suggests" in warning.lower() for warning in loaded.warnings)


def test_empty_bytes_are_rejected():
    with pytest.raises(NoImageContentError):
        load_image_bytes(b"", "empty.png")


def test_non_image_bytes_are_rejected():
    with pytest.raises(InvalidImageError) as excinfo:
        load_image_bytes(b"this is not an image", "fake.png")
    assert "not a readable image" in excinfo.value.message


def test_byte_limit_is_enforced():
    with pytest.raises(ImageTooLargeError):
        load_image_bytes(_png(Image.new("RGB", (10, 10))), "big.png", max_bytes=10)


def test_pixel_limit_is_enforced():
    with pytest.raises(ImageTooLargeError):
        load_image_bytes(_png(Image.new("RGB", (300, 300))), "big.png", max_pixels=1000)


def test_pixel_limit_is_checked_before_pixels_are_decoded(monkeypatch):
    data = _png(Image.new("RGB", (300, 300)))
    decoded = False

    def fail(self):
        nonlocal decoded
        decoded = True
        raise AssertionError("pixel decode must not run past the limit")

    monkeypatch.setattr(Image.Image, "load", fail)
    with pytest.raises(ImageTooLargeError):
        load_image_bytes(data, "big.png", max_pixels=1000)
    assert decoded is False


def test_tiny_image_is_rejected():
    with pytest.raises(NoImageContentError):
        load_image_bytes(_png(Image.new("RGB", (1, 1))), "tiny.png")


def test_unsupported_format_is_rejected():
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16)).save(buffer, "PPM")
    with pytest.raises(UnsupportedFormatError):
        load_image_bytes(buffer.getvalue(), "image.ppm")


def test_load_image_path_roundtrip(tmp_path: Path):
    path = tmp_path / "source.png"
    path.write_bytes(_png(Image.new("RGB", (24, 16), "white")))

    loaded = load_image_path(path)

    assert loaded.meta.filename == "source.png"
    assert loaded.width == 24


def test_load_image_path_missing_file(tmp_path: Path):
    with pytest.raises(InvalidImageError):
        load_image_path(tmp_path / "missing.png")


def test_encode_png_roundtrips_pixels():
    array = np.zeros((6, 9, 3), dtype=np.uint8)
    array[:, :, 0] = 200
    decoded = load_image_bytes(encode_png(array), "roundtrip.png")
    assert decoded.array.tolist() == array.tolist()


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("../../etc/passwd.png", "passwd.png"),
        ("my report (final).png", "my-report-final-.png"),
        ("", "image"),
        ("....png", "png"),
    ],
)
def test_safe_filename_strips_paths_and_odd_characters(raw, expected):
    assert safe_filename(raw) == expected


def test_safe_stem_and_format_bytes():
    assert safe_stem("/tmp/some file.PNG") == "some-file"
    assert safe_stem("", fallback="fallback") == "fallback"
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(5 * 1024 * 1024) == "5.0 MB"
