"""Run BlurX over the bundled samples and print an honest summary.

    .venv/bin/python scripts/demo.py                 # analyse, no artifacts
    .venv/bin/python scripts/demo.py --out demo-output
    .venv/bin/python scripts/demo.py --ai heuristic

The script is intentionally small: it uses the same public pipeline the CLI and
web app use, so what you see here is exactly what the application produces.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from blurx.config import AISettings, AppSettings  # noqa: E402
from blurx.pipeline import BlurXPipeline  # noqa: E402
from blurx.reporting import write_artifacts  # noqa: E402

SAMPLES = ROOT / "blurx" / "web" / "static" / "samples"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Write artifacts under this directory")
    parser.add_argument(
        "--ai",
        choices=("none", "heuristic", "ollama"),
        default="none",
        help="Contextual suggestion provider (never auto-applied)",
    )
    parser.add_argument("--data-dir", type=Path, default=Path("/tmp/opencode/blurx-demo-data"))
    args = parser.parse_args(argv)

    if not SAMPLES.is_dir():
        print("Samples are missing. Run scripts/make_samples.py first.", file=sys.stderr)
        return 2

    settings = AppSettings(
        data_dir=str(args.data_dir),
        log_level="WARNING",
        ai=AISettings(provider=args.ai),
    )
    pipeline = BlurXPipeline(settings)

    images = sorted(SAMPLES.glob("*.png"))
    if not images:
        print("No sample images found.", file=sys.stderr)
        return 2

    print(f"{'sample':<22} {'conf':>5}  {'lang':<10} {'src':<20} warnings")
    print("-" * 82)
    failures = 0
    for image in images:
        try:
            result = pipeline.analyze_file(image)
        except Exception as exc:  # pragma: no cover - demo diagnostics
            failures += 1
            print(f"{image.name:<22} {'!':>5}  {type(exc).__name__}: {exc}")
            continue

        warnings = ", ".join(warning["code"] for warning in result.warnings) or "-"
        print(
            f"{image.name:<22} {result.ocr['confidence']:>5.1f}  "
            f"{result.code['language']:<10} {result.code['source']:<20} {warnings}"
        )
        if args.out:
            target = args.out / image.stem
            write_artifacts(result, target)

    if args.out:
        print(f"\nArtifacts written to {args.out}")

    if failures:
        return 1
    print(
        "\nReminder: OCR text is in result.ocr; code layout is derived; "
        "any suggestion is a guess and is never merged automatically."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
