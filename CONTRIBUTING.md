# Contributing to BlurX

Thanks for helping. BlurX is a small local-first project, so the most useful
contributions are focused fixes, new test images that expose a real failure, and
honest documentation improvements.

## Ground rules

1. **Never invent output.** OCR text, the derived code view and AI suggestions
   must stay separate. A suggestion is always a guess until a human applies it.
2. **No silent rewrites.** Normalisation, indentation and token flags must be
   visible in the report. If a change cannot be explained in the report, it does
   not belong in the pipeline.
3. **No fabricated measurements.** Benchmark numbers must come from
   `scripts/benchmark.py` (or a documented equivalent) on a named machine and
   toolchain. Do not adjust the README table by hand.
4. **Keep the core install light.** A heavy OCR backend, browser automation, or
   server dependency goes into an optional extra, never into `dependencies`.
5. **Preserve the honest limits.** Do not remove the opaque-redaction warning or
   turn a low-confidence result into a confident one.

## Development setup

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/blurx doctor
```

Tesseract must be installed and on `PATH` for the integration tests. On Debian
or Ubuntu:

```bash
sudo apt install tesseract-ocr tesseract-ocr-eng
```

## Checks before a pull request

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/mypy
.venv/bin/python -m build
```

The test suite uses synthetic images rendered with a real monospace font, so it
does not depend on committed fixtures for the core OCR path. Add a regression
test for every bug: render the smallest image that reproduces it and assert the
warning, confidence or provenance field that should change.

## Code style

- Python 3.11+, `from __future__ import annotations`, dataclasses for settings.
- Keep functions small and deterministic; no hidden network calls.
- Use the existing `BlurXError` subclasses with a `hint` for user-facing errors.
- Public behaviour changes need a test and a `CHANGELOG.md` entry.
- Run `ruff check .` and `mypy` before committing. Both are enforced in CI.

## Adding an OCR backend

The backend interface lives in `blurx/ocr/base.py`:

1. Subclass `OcrEngine`, set `name`, `version` and `supports_psm`, and implement
   `run(image, variant, psm) -> OcrPass`.
2. Return `OcrLine`/`OcrWord` objects in image coordinates (not pixels) and set
   `OcrPass.engine` to your backend name.
3. Register the factory in `blurx/ocr/__init__.py` and expose the optional import
   behind an extra in `pyproject.toml`.
4. Add a fake-engine test that exercises fusion and provenance without requiring
   the real dependency.
5. Document how to install it and what it downloads on first use.

Tesseract remains the default. A backend that is unavailable must report an
actionable `OcrUnavailableError`, not crash the pipeline.

## Adding a benchmark condition

Extend `scripts/benchmark.py`, then regenerate both `benchmarks/results.json`
and `benchmarks/results.md`:

```bash
.venv/bin/python scripts/benchmark.py
```

Copy the new table into `README.md` only from the generated output, and state the
machine and tool versions used. Never round a result up.

## Regenerating the README media

The demo video and screenshots are real captures of the running app:

```bash
.venv/bin/pip install -e ".[media]"
.venv/bin/blurx serve --port 8232 &
.venv/bin/python scripts/capture_media.py
.venv/bin/python scripts/build_media.py
BLURX_MEDIA_URL=http://127.0.0.1:8232 \
  .venv/bin/python scripts/capture_pricing.py
```

Do not commit screenshots of a mock-up as if they were the real UI.

## Project layout

```
blurx/
  blurx/
    config.py            validated TOML/env settings
    io_utils.py          hardened image loading and safe names
    preprocessing.py     deterministic OpenCV variants
    fusion.py            confidence-aware line fusion
    ocr/                 OCR interface, Tesseract adapter, optional PaddleOCR
    code_analysis.py     language detection, layout, symbol audit
    reconstruction/      disabled/heuristic/Ollama providers + validators
    redaction.py         opaque-region warning heuristic
    pipeline.py          orchestration and the result schema
    reporting.py         JSON/Markdown/artifact export
    cli.py               analyze, batch, serve, doctor, license
    web/                 Flask API, templates, static assets, samples
  tests/                 unit and integration tests
  scripts/               benchmark, samples, demo and media capture
  docs/                  deployment, hosting, privacy and commercial notes
```

## Commit messages

Use a short imperative subject and explain the user-visible effect in the body.
Examples from the history:

```
fix: enforce upload, bind and access-key safety
feat: add a pluggable OCR backend layer with optional PaddleOCR
docs: put the live URL and the Pro price at the top of the README
```

Keep unrelated refactors out of a fix. If a change affects output, state how it
affects confidence, warnings or provenance.

## Reporting security issues

Do not open a public issue for an unpatched vulnerability. Follow
[`SECURITY.md`](SECURITY.md).
