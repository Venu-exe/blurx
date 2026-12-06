"""Generate the sample images bundled with the BlurX web UI.

Run from the project root:

    .venv/bin/python scripts/make_samples.py

The images are rendered locally with Pillow, so they are reproducible and free
of third-party content. They demonstrate clean OCR, blur, pixelation and an
opaque redaction (which BlurX intentionally refuses to invent).
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "blurx" / "web" / "static" / "samples"
MONO = "/usr/share/fonts/TTF/DejaVuSansMono.ttf"
SANS = "/usr/share/fonts/TTF/DejaVuSans.ttf"


def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default(size=size)


def render(
    lines: list[str],
    *,
    size: tuple[int, int],
    font_path: str = MONO,
    font_size: int = 26,
    line_gap: int = 18,
    padding: int = 34,
    background: str = "#ffffff",
    foreground: str = "#111827",
) -> Image.Image:
    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    font = _font(font_path, font_size)
    for index, line in enumerate(lines):
        draw.text(
            (padding, padding + index * (font_size + line_gap)),
            line,
            font=font,
            fill=foreground,
        )
    return image


def save(image: Image.Image, name: str) -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    image.save(TARGET / name, "PNG", optimize=True)


def main() -> None:
    code = [
        "def calculate_total(items, tax_rate):",
        "    total = 0",
        "    for item in items:",
        "        total += item.price",
        "    return total * (1 + tax_rate)",
    ]

    save(render(code, size=(1080, 340)), "code-clean.png")

    blurred = render(code, size=(1080, 340)).filter(ImageFilter.GaussianBlur(1.1))
    save(blurred, "code-blurred.png")

    pixelated = render(code, size=(1080, 340))
    small = pixelated.resize((pixelated.width // 5, pixelated.height // 5), Image.BILINEAR)
    save(small.resize(pixelated.size, Image.NEAREST), "code-pixelated.png")

    report = [
        "Quarterly access review",
        "Owner: security-operations",
        "Findings: 12 triaged, 0 open",
        "Next review: 2027-01-15",
    ]
    save(
        render(
            report,
            size=(980, 280),
            font_path=SANS,
            font_size=24,
            line_gap=20,
        ),
        "document.png",
    )

    redacted = render(
        [
            "user: alice",
            "token: sk_live_1234567890",
            "role: administrator",
        ],
        size=(900, 250),
    )
    ImageDraw.Draw(redacted).rectangle([150, 62, 700, 104], fill="#000000")
    save(redacted, "redacted.png")

    manifest = {
        "generated_by": "scripts/make_samples.py",
        "samples": [
            {
                "name": "Clean code",
                "file": "code-clean.png",
                "label": "Clean code",
                "description": "Crisp Python snippet; shows OCR plus geometric indentation.",
            },
            {
                "name": "Blurred code",
                "file": "code-blurred.png",
                "label": "Blurred code",
                "description": "Gaussian blur; enhancement variants and fusion do the work.",
            },
            {
                "name": "Pixelated code",
                "file": "code-pixelated.png",
                "label": "Pixelated",
                "description": "Low-resolution capture; expect low confidence and warnings.",
            },
            {
                "name": "Document",
                "file": "document.png",
                "label": "Document",
                "description": "Proportional text; document mode keeps layout without fake indentation.",
            },
            {
                "name": "Opaque redaction",
                "file": "redacted.png",
                "label": "Redacted",
                "description": "The covered token is physically absent; BlurX must not invent it.",
            },
        ],
    }
    (TARGET / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Wrote {len(manifest['samples'])} samples to {TARGET}")


if __name__ == "__main__":
    main()
