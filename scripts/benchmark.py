"""Measure BlurX OCR accuracy on synthetic, controlled degradations.

The benchmark renders a code sample and a prose sample with a real monospace
font, applies one degradation at a time (Gaussian blur, pixelation, or JPEG
compression), runs the public pipeline, and reports character error rate (CER)
and word error rate (WER) against the known reference text.

This is a *synthetic* benchmark. It measures how the pipeline behaves on the
exact degradations below, not how it will behave on every real screenshot.

Run from the project root:

    .venv/bin/python scripts/benchmark.py
    .venv/bin/python scripts/benchmark.py --out-dir benchmarks

The script writes a JSON file and a Markdown table and also prints the table.
"""

from __future__ import annotations

import argparse
import io
import json
import platform
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

from blurx import __version__  # noqa: E402
from blurx.config import AppSettings, PreprocessSettings, OCRSettings  # noqa: E402
from blurx.pipeline import BlurXPipeline  # noqa: E402

MONO_CANDIDATES = [
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]

CODE_REFERENCE = """\
def merge_intervals(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged
""".strip("\n")

PROSE_REFERENCE = """\
The access review found twelve stale accounts.
Each owner confirmed the change before it was applied.
No customer data was exposed during the incident.
The next review is scheduled for January.
""".strip("\n")


@dataclass(frozen=True)
class Degradation:
    family: str
    level: str
    apply: Callable[[Image.Image], Image.Image]
    jpeg_quality: int | None = None


def _font_path() -> str:
    for candidate in MONO_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise SystemExit("No monospace font found; install DejaVu Sans Mono first.")


def render(text: str, *, font_size: int = 28, padding: int = 34) -> Image.Image:
    lines = text.splitlines()
    font = ImageFont.truetype(_font_path(), font_size)
    probe = Image.new("RGB", (10, 10), "white")
    draw = ImageDraw.Draw(probe)
    widths = []
    for line in lines:
        box = draw.textbbox((0, 0), line or " ", font=font)
        widths.append(box[2] - box[0])
    width = max(widths + [120]) + padding * 2
    height = len(lines) * (font_size + 16) + padding * 2
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        draw.text(
            (padding, padding + index * (font_size + 16)),
            line,
            font=font,
            fill="black",
        )
    return image


def _pixelate(size: int) -> Callable[[Image.Image], Image.Image]:
    def apply(image: Image.Image) -> Image.Image:
        width, height = image.size
        small = image.resize(
            (max(1, width // size), max(1, height // size)),
            Image.BILINEAR,
        )
        return small.resize((width, height), Image.NEAREST)

    return apply


DEGRADATIONS: tuple[Degradation, ...] = (
    Degradation("none", "clean", lambda image: image),
    *(
        Degradation("gaussian_blur", f"sigma {sigma}", lambda image, s=sigma: image.filter(ImageFilter.GaussianBlur(s)))
        for sigma in (0.6, 1.2, 2.0)
    ),
    *(
        Degradation("pixelation", f"block {size}", _pixelate(size))
        for size in (2, 4, 8)
    ),
    *(
        Degradation("jpeg", f"quality {quality}", lambda image: image, jpeg_quality=quality)
        for quality in (30, 15, 5)
    ),
)


def _encode(image: Image.Image, *, jpeg_quality: int | None) -> bytes:
    output = io.BytesIO()
    if jpeg_quality is not None:
        image.save(output, "JPEG", quality=jpeg_quality)
    else:
        image.save(output, "PNG")
    return output.getvalue()


def _normalise(text: str) -> str:
    """Collapse whitespace; keep case and punctuation because they carry meaning."""
    return re.sub(r"\s+", " ", text).strip()


def _edit_distance(left: list, right: list) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, left_item in enumerate(left, 1):
        current = [i]
        for j, right_item in enumerate(right, 1):
            insertion = current[j - 1] + 1
            deletion = previous[j] + 1
            substitution = previous[j - 1] + (left_item != right_item)
            current.append(min(insertion, deletion, substitution))
        previous = current
    return previous[-1]


def cer(reference: str, hypothesis: str) -> float:
    reference = _normalise(reference)
    hypothesis = _normalise(hypothesis)
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return _edit_distance(list(reference), list(hypothesis)) / len(reference)


def wer(reference: str, hypothesis: str) -> float:
    reference_words = _normalise(reference).split()
    hypothesis_words = _normalise(hypothesis).split()
    if not reference_words:
        return 0.0 if not hypothesis_words else 1.0
    return _edit_distance(reference_words, hypothesis_words) / len(reference_words)


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _markdown(rows: list[dict], summary: list[dict], settings: dict) -> str:
    lines = [
        "# BlurX synthetic accuracy benchmark",
        "",
        "Generated by `scripts/benchmark.py`. CER/WER are measured on the fused "
        "raw OCR text (`ocr.text`), against the exact text rendered into the image.",
        "Whitespace runs are collapsed before comparison; case and punctuation are kept.",
        "",
        f"- BlurX {settings['blurx_version']} · Python {settings['python']} · "
        f"Tesseract {settings['tesseract']}",
        f"- Preprocessing max variants: {settings['max_variants']} · "
        f"OCR PSM modes: {settings['psm_modes']} · Languages: {settings['languages']}",
        f"- Font: `{settings['font']}` at {settings['font_size']} px",
        "",
        "> This is a synthetic benchmark on one font and one image per condition. "
        "It is not a general accuracy claim.",
        "",
        "## Per degradation",
        "",
        "| Degradation | Level | Code CER | Code WER | Prose CER | Prose WER |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for item in summary:
        lines.append(
            f"| {item['family']} | {item['level']} | {_pct(item['code_cer'])} "
            f"| {_pct(item['code_wer'])} | {_pct(item['prose_cer'])} "
            f"| {_pct(item['prose_wer'])} |"
        )
    lines.extend(
        [
            "",
            "## Raw runs",
            "",
            "| Sample | Degradation | Level | CER | WER | OCR confidence | Passes |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for item in rows:
        lines.append(
            f"| {item['sample']} | {item['degradation']} | {item['level']} "
            f"| {_pct(item['cer'])} | {_pct(item['wer'])} "
            f"| {item['ocr_confidence']:.1f}% | {item['passes_used']} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_benchmark(
    *,
    out_dir: Path,
    max_variants: int | None,
    psm_modes: tuple[int, ...] | None,
) -> dict:
    settings = AppSettings(
        data_dir=str(out_dir / "_pipeline-data"),
        log_level="ERROR",
        preprocessing=PreprocessSettings(
            max_variants=max_variants or PreprocessSettings().max_variants
        ),
        ocr=OCRSettings(psm_modes=psm_modes or OCRSettings().psm_modes),
    )
    pipeline = BlurXPipeline(settings)
    font = _font_path()

    samples = {"code": CODE_REFERENCE, "prose": PROSE_REFERENCE}
    rows: list[dict] = []
    for sample_name, reference in samples.items():
        base = render(reference)
        for degradation in DEGRADATIONS:
            degraded = degradation.apply(base)
            data = _encode(degraded, jpeg_quality=degradation.jpeg_quality)
            started = time.perf_counter()
            result = pipeline.analyze_bytes(
                data,
                f"{sample_name}-{degradation.family}-{degradation.level}.png",
                mode="code" if sample_name == "code" else "document",
            )
            elapsed = time.perf_counter() - started
            hypothesis = result.ocr["text"]
            code_hypothesis = result.code["text"]
            row = {
                "sample": sample_name,
                "degradation": degradation.family,
                "level": degradation.level,
                "cer": round(cer(reference, hypothesis), 4),
                "wer": round(wer(reference, hypothesis), 4),
                "code_cer": round(cer(reference, code_hypothesis), 4),
                "code_wer": round(wer(reference, code_hypothesis), 4),
                "ocr_confidence": round(result.ocr["confidence"], 2),
                "passes_used": result.ocr["passes_used"],
                "seconds": round(elapsed, 3),
                "reference": reference,
                "hypothesis": hypothesis,
            }
            rows.append(row)
            print(
                f"{sample_name:<5} {degradation.family:<14} {degradation.level:<12} "
                f"CER {_pct(row['cer']):>6}  WER {_pct(row['wer']):>6}  "
                f"conf {row['ocr_confidence']:>5.1f}%  {elapsed:.1f}s",
                file=sys.stderr,
            )

    summary: list[dict] = []
    for degradation in DEGRADATIONS:
        group = [
            row
            for row in rows
            if row["degradation"] == degradation.family and row["level"] == degradation.level
        ]
        if not group:
            continue
        code = next(item for item in group if item["sample"] == "code")
        prose = next(item for item in group if item["sample"] == "prose")
        summary.append(
            {
                "family": degradation.family,
                "level": degradation.level,
                "code_cer": code["cer"],
                "code_wer": code["wer"],
                "prose_cer": prose["cer"],
                "prose_wer": prose["wer"],
                "code_confidence": code["ocr_confidence"],
                "prose_confidence": prose["ocr_confidence"],
            }
        )

    from blurx.ocr.tesseract_engine import tesseract_version

    try:
        tesseract = tesseract_version()
    except Exception:  # pragma: no cover - benchmark diagnostics
        tesseract = "unavailable"

    snapshot = {
        "blurx_version": __version__,
        "python": platform.python_version(),
        "tesseract": str(tesseract),
        "font": font,
        "font_size": 28,
        "max_variants": settings.preprocessing.max_variants,
        "psm_modes": list(settings.ocr.psm_modes),
        "languages": list(settings.ocr.languages),
    }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": snapshot,
        "methodology": {
            "samples": "one synthetic code sample and one synthetic prose sample",
            "degradations": "clean; Gaussian blur 0.6/1.2/2.0; "
            "pixelation block 2/4/8; JPEG quality 30/15/5",
            "metric": "CER/WER on fused raw OCR text; whitespace collapsed, "
            "case and punctuation preserved",
            "caveat": "synthetic benchmark on one monospace font; not a general claim",
        },
        "results": rows,
        "summary": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "benchmarks")
    parser.add_argument("--max-variants", type=int, default=None)
    parser.add_argument("--psm", default=None, help="Comma-separated PSM modes, e.g. 6,3")
    parser.add_argument(
        "--no-write", action="store_true", help="Print the table without writing files"
    )
    args = parser.parse_args(argv)

    psm_modes = None
    if args.psm:
        psm_modes = tuple(int(item) for item in args.psm.split(",") if item.strip())

    try:
        payload = run_benchmark(
            out_dir=args.out_dir, max_variants=args.max_variants, psm_modes=psm_modes
        )
    except Exception as exc:  # pragma: no cover - benchmark diagnostics
        print(f"benchmark failed: {exc}", file=sys.stderr)
        return 2

    markdown = _markdown(payload["results"], payload["summary"], payload["settings"])
    print(markdown)
    if not args.no_write:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "results.json").write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
        (args.out_dir / "results.md").write_text(markdown + "\n", encoding="utf-8")
        print(f"Wrote {args.out_dir / 'results.json'} and {args.out_dir / 'results.md'}",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
