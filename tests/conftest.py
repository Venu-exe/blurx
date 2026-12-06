"""Shared fixtures: synthetic screenshots rendered with real fonts."""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from blurx.code_analysis import FusedPage
from blurx.config import (
    AISettings,
    AppSettings,
    CodeSettings,
    FusionSettings,
    OCRSettings,
    PreprocessSettings,
    WebSettings,
)
from blurx.pipeline import BlurXPipeline

MONO_CANDIDATES = [
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
]
SANS_CANDIDATES = [
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
]


def _first_existing(paths: list[str]) -> str | None:
    return next((path for path in paths if Path(path).is_file()), None)


MONO_FONT = _first_existing(MONO_CANDIDATES)
SANS_FONT = _first_existing(SANS_CANDIDATES)


def render_text_image(
    lines: list[str],
    *,
    font_size: int = 28,
    mono: bool = True,
    padding: int = 30,
    line_gap: int = 16,
    background: str = "white",
    foreground: str = "black",
    blur: float = 0.0,
    pixelate: int = 0,
    noise: float = 0.0,
    rotate: float = 0.0,
    redaction: tuple[int, int, int] | None = None,
    jpeg_quality: int | None = None,
    size: tuple[int, int] | None = None,
) -> bytes:
    """Render text and apply controlled degradation. Returns PNG/JPEG bytes."""
    font_path = MONO_FONT if mono else SANS_FONT
    if not font_path:
        pytest.skip("No suitable system font found for rendering test images")
    font = ImageFont.truetype(font_path, font_size)

    if size is None:
        probe = Image.new("RGB", (10, 10), background)
        draw = ImageDraw.Draw(probe)
        widths = []
        for line in lines:
            box = draw.textbbox((0, 0), line or " ", font=font)
            widths.append(box[2] - box[0])
        width = max(widths + [120]) + padding * 2
        height = max(40, len(lines) * (font_size + line_gap)) + padding * 2
        size = (width, height)

    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        draw.text(
            (padding, padding + index * (font_size + line_gap)),
            line,
            font=font,
            fill=foreground,
        )

    if redaction:
        line_index, start_x, end_x = redaction
        top = padding + line_index * (font_size + line_gap) - 4
        draw.rectangle(
            [start_x, top, end_x, top + font_size + 8],
            fill="black",
        )

    if rotate:
        image = image.rotate(rotate, expand=True, fillcolor=background, resample=Image.BICUBIC)

    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))

    if pixelate > 1:
        width, height = image.size
        small = image.resize((max(1, width // pixelate), max(1, height // pixelate)), Image.BILINEAR)
        image = small.resize((width, height), Image.NEAREST)

    if noise:
        array = np.asarray(image).astype(np.int16)
        generator = np.random.default_rng(7)
        array = np.clip(array + generator.normal(0, noise, array.shape), 0, 255).astype(np.uint8)
        image = Image.fromarray(array)

    output = io.BytesIO()
    if jpeg_quality is not None:
        image.save(output, "JPEG", quality=jpeg_quality)
    else:
        image.save(output, "PNG")
    return output.getvalue()


def png_to_bgr(data: bytes) -> np.ndarray:
    array = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert array is not None
    return array


@pytest.fixture
def code_lines() -> list[str]:
    return [
        "def calculate_total(items, tax_rate):",
        "    total = 0",
        "    for item in items:",
        "        total += item.price",
        "    return total * (1 + tax_rate)",
    ]


@pytest.fixture
def clean_code_png(code_lines) -> bytes:
    return render_text_image(code_lines, font_size=26)


@pytest.fixture
def blurred_code_png(code_lines) -> bytes:
    return render_text_image(code_lines, font_size=26, blur=0.9)


@pytest.fixture
def document_png() -> bytes:
    return render_text_image(
        [
            "Quarterly security review",
            "All findings were triaged by the response team.",
            "No customer data was exposed during the incident.",
        ],
        font_size=26,
        mono=False,
        line_gap=18,
    )


@pytest.fixture
def redacted_png() -> bytes:
    return render_text_image(
        ["user: alice", "token: sk_live_1234567890", "role: administrator"],
        font_size=26,
        redaction=(1, 150, 620),
    )


@pytest.fixture
def test_settings(tmp_path) -> AppSettings:
    return AppSettings(
        data_dir=str(tmp_path / "data"),
        log_level="WARNING",
        preprocessing=PreprocessSettings(max_variants=5, max_dimension=2200),
        ocr=OCRSettings(psm_modes=(6,), timeout_seconds=30.0),
        fusion=FusionSettings(),
        code=CodeSettings(),
        ai=AISettings(provider="none"),
        web=WebSettings(max_upload_mb=10, max_files=4, max_pixels=30_000_000),
    )


@pytest.fixture
def pipeline(test_settings) -> BlurXPipeline:
    return BlurXPipeline(test_settings)


@pytest.fixture
def fused_page_factory():
    """Build a FusedPage with normalised geometry for code-layout tests."""

    def build(
        rows: list[tuple[str, float]],
        *,
        glyph_width: float = 0.01,
        confidence: float = 90.0,
    ) -> FusedPage:
        from blurx.fusion import FusedLine
        from blurx.ocr.base import BBox, OcrWord

        fused_lines = []
        for text, x in rows:
            words = []
            cursor = x
            for token in text.split(" "):
                if not token:
                    cursor += glyph_width
                    continue
                width = glyph_width * len(token)
                words.append(
                    OcrWord(
                        text=token,
                        confidence=confidence,
                        bbox=BBox(cursor, 0.1, width, 0.03),
                    )
                )
                cursor += width + glyph_width
            if not words:
                continue
            start = words[0].bbox.x
            end = words[-1].bbox.right
            fused_lines.append(
                FusedLine(
                    text=text,
                    confidence=confidence,
                    bbox=BBox(start, words[0].bbox.y, end - start, words[0].bbox.height),
                    words=words,
                    support=2,
                )
            )
        return FusedPage(
            lines=fused_lines,
            passes_used=2,
            baseline_variant="original",
            baseline_psm=6,
            mean_confidence=confidence,
            word_count=sum(len(line.words) for line in fused_lines),
            agreement=1.0,
        )

    return build


@pytest.fixture(scope="session")
def tesseract_report() -> dict:
    from blurx.ocr.tesseract_engine import installation_report

    return installation_report()


@pytest.fixture(scope="session")
def require_tesseract(tesseract_report) -> dict:
    if not tesseract_report.get("available"):
        pytest.skip(f"Tesseract is unavailable: {tesseract_report.get('error')}")
    return tesseract_report


@pytest.fixture(scope="session")
def analyzed_code(require_tesseract, tmp_path_factory) -> object:
    """Run the full pipeline once for report-rendering tests."""
    settings = AppSettings(
        data_dir=str(tmp_path_factory.mktemp("blurx-data")),
        log_level="WARNING",
        preprocessing=PreprocessSettings(max_variants=4, max_dimension=2200),
        ocr=OCRSettings(psm_modes=(6,), timeout_seconds=30.0),
        ai=AISettings(provider="none"),
        web=WebSettings(max_upload_mb=10, max_files=2),
    )
    sample = render_text_image(
        [
            "def calculate_total(items):",
            "    total = 0",
            "    for item in items:",
            "        total += item.price",
            "    return total",
        ],
        font_size=26,
    )
    return BlurXPipeline(settings).analyze_bytes(sample, "snippet.py")
