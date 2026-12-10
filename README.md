# BlurX — text and source-code restoration from images

[![CI](https://github.com/Venu-exe/blurx/actions/workflows/ci.yml/badge.svg)](https://github.com/Venu-exe/blurx/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

BlurX is a local Python application that makes blurred, compressed, pixelated
or otherwise damaged text readable, then extracts it with OCR while keeping the
provenance of every piece of output explicit.

It is built around one rule: **recovering text means reading information that
is still present in the pixels.** BlurX enhances visibility, fuses several OCR
passes, and reconstructs code layout from geometry. It never fills gaps with
invented characters, and it never presents an AI guess as extracted text.

**Try it live:** <https://blurx.onrender.com/> · **Run it yourself:** MIT, no
account or paid API. Hosting and the optional Pro tier are documented in
[`docs/DEPLOY.md`](docs/DEPLOY.md) and [`docs/MONEY.md`](docs/MONEY.md).

## Demo

Everything below is a real recording of this application — the web workbench
analysing a bundled blurred sample, the code view with reconstructed
indentation, the opaque-redaction warning, and the CLI.

![BlurX demo: restoring source code from a blurred screenshot in the web workbench](docs/media/blurx-demo.gif)

**[▶ Download the MP4 demo (33 s, 580 KB)](docs/media/blurx-demo.mp4)** ·
[poster frame](docs/media/blurx-demo-poster.png)

## What it does

- **Image enhancement (OpenCV):** deskew, grayscale, upscaling, denoising,
  CLAHE contrast, unsharp masking, adaptive/Otsu thresholding, Wiener and
  Richardson–Lucy deconvolution. Every variant is deterministic and described
  in the report.
- **Multi-pass OCR (Tesseract):** several enhanced variants and page
  segmentation modes are read independently, then fused line by line with
  confidence and cross-variant agreement.
- **Pluggable OCR:** Tesseract is the default. PaddleOCR is an optional extra
  and can run beside Tesseract; fusion keeps per-engine provenance.
- **Code-aware output:** language detection from content and filename,
  geometric indentation recovery, conservative Unicode punctuation
  normalisation with a change log, bracket-balance sanity checks, and
  low-confidence token spans.
- **Optional local suggestions:** a fully offline heuristic provider or a
  locally hosted Ollama model can propose replacements for uncertain tokens.
  Suggestions are structurally validated, shown separately, tagged
  `ai_prediction`, and are **never applied automatically**.
- **Provenance and confidence:** raw OCR text, the derived code view and AI
  guesses live in separate fields with different `source` values.
- **Batch processing:** CLI directories, recursive scans, parallel workers, and
  multi-file web uploads.
- **Local web UI:** original/enhanced panels, OCR/code/AI tabs, confidence
  gauge, warnings, OCR pass table, downloads (TXT, code, Markdown, JSON).
- **No paid APIs or network calls** are required. Ollama is optional and only
  used when explicitly selected.

## Screenshots

| | |
| --- | --- |
| ![The workbench with a sample image queued](docs/media/02-sample-selected.png) | ![Raw OCR output with confidence and pass metadata](docs/media/03-result-ocr.png) |
| **Workbench** — drop a file or pick a bundled sample | **Raw OCR** — fused text with confidence, agreement and pass count |
| ![Code view with reconstructed indentation](docs/media/04-result-code.png) | ![Critical warning for an opaque redaction](docs/media/07-opaque-redaction-warning.png) |
| **Code view** — indentation rebuilt from word geometry | **Honesty** — content under an opaque bar is reported as unrecoverable, never invented |

More: [AI guesses tab](docs/media/05-ai-guesses-tab.png) ·
[provenance and OCR passes](docs/media/06-provenance-passes.png) ·
[plans on the front page](docs/media/09-plans.png) ·
[pricing and UPI checkout](docs/media/08-pricing.png) ·
[home screen](docs/media/01-workbench-home.png)

## Quick start

### Requirements

- Python 3.11+
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) with language data
  (for example `eng`)
- Linux, macOS or Windows; the project is developed and tested on Linux

Install Tesseract:

```bash
# Arch Linux
sudo pacman -S tesseract tesseract-data-eng

# Debian / Ubuntu
sudo apt install tesseract-ocr tesseract-ocr-eng
```

### Install

```bash
cd blurx
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Or, with an existing environment:

```bash
.venv/bin/pip install -r requirements.txt
```

The package is PyPI-ready (`python -m build` produces a wheel and an sdist with
the console script and web assets), but no public release has been published
yet. Until then, install from a checkout or from a locally built wheel:

```bash
python -m build
pip install dist/blurx-1.0.0-py3-none-any.whl
blurx --version
```

The `blurx` command and `python -m blurx` are equivalent. Optional extras:
`.[serve]` for gunicorn, `.[paddle]` for PaddleOCR, `.[media]` for the
screenshot/video scripts.

### Run it

```bash
# Check the local stack (Tesseract, languages, OpenCV, writable data dir)
.venv/bin/blurx doctor

# Analyse one image and write artifacts
.venv/bin/blurx analyze screenshot.png --out blurx-output

# Analyse a directory recursively, with local keyword suggestions
.venv/bin/blurx analyze ./shots --recursive --ai heuristic --workers 4

# Machine-readable output (no artifacts)
.venv/bin/blurx analyze screenshot.png --json --no-artifacts

# Start the local web workbench
.venv/bin/blurx serve --open
```

Each analysis writes, in the output directory:

| File | Contents |
| --- | --- |
| `<name>.original.png` | EXIF-normalised source pixels |
| `<name>.enhanced.png` | Readable preview (image processing only) |
| `<name>.ocr.txt` | Fused OCR text, unmodified |
| `<name>.code.<ext>` | Code view: OCR + geometry + logged normalisation |
| `<name>.report.md` | Human-readable report with provenance and evidence map |
| `<name>.report.json` | Full structured result for automation |
| `<name>.suggestions.md` | Present only when guesses were produced |

### Optional OCR backends

Tesseract is the default and the only backend in the core install. PaddleOCR is
an optional extra; nothing heavy is installed unless you ask for it:

```bash
.venv/bin/pip install -e ".[paddle]"

# Use PaddleOCR alone, or both and let fusion compare them
.venv/bin/blurx analyze screenshot.png --ocr-backends paddle
.venv/bin/blurx analyze screenshot.png --ocr-backends tesseract,paddle
```

The same choice can live in `blurx.toml`:

```toml
[ocr]
backends = ["tesseract", "paddle"]
paddle_lang = "en"
```

Fused lines keep per-backend provenance: the result records which engine
produced each pass, which engine won fusion for each line, and an `engines`
summary. PaddleOCR may download model weights on first use, so it is not fully
offline until those weights are cached.

## Honest limits

- Text behind opaque redaction, cropping or destructive pixelation is gone.
  BlurX detects likely redaction bars and warns; it does not reconstruct them.
- Tesseract confidence is a relative score, not a calibrated probability.
- Very low-resolution glyphs are inherently ambiguous. BlurX reports low
  confidence rather than guessing.
- Indentation is estimated from word positions and can be off by a space.
- Deskew corrects small in-plane rotations only. Strong perspective, page
  curvature or 3-D warping is not unwarped and will hurt accuracy.
- AI suggestions are predictions. They require independent verification.
- Suspected code-symbol confusions are flagged for review, not rewritten. Any
  Unicode punctuation normalisation is listed in the report with its original
  and replacement characters.

## Measured accuracy

`scripts/benchmark.py` renders one synthetic code sample and one synthetic prose
sample in DejaVu Sans Mono (28 px), applies one degradation at a time, runs the
public pipeline, and measures character/word error rate against the exact text
that was rendered. These are the results from a run on Linux with Python 3.14.10
and Tesseract 5.5.4, default preprocessing (7 variants) and PSM modes 6 and 3:

| Degradation | Level | Code CER | Code WER | Prose CER | Prose WER |
| --- | --- | ---: | ---: | ---: | ---: |
| none | clean | 0.0% | 0.0% | 0.0% | 0.0% |
| Gaussian blur | sigma 0.6 | 0.0% | 0.0% | 0.0% | 0.0% |
| Gaussian blur | sigma 1.2 | 0.0% | 0.0% | 0.0% | 0.0% |
| Gaussian blur | sigma 2.0 | 2.4% | 16.0% | 0.0% | 0.0% |
| Pixelation | block 2 | 0.0% | 0.0% | 0.0% | 0.0% |
| Pixelation | block 4 | 9.2% | 52.0% | 4.7% | 25.8% |
| Pixelation | block 8 | 83.5% | 248.0% | 92.8% | 100.0% |
| JPEG | quality 30 | 0.5% | 4.0% | 0.0% | 0.0% |
| JPEG | quality 15 | 0.5% | 4.0% | 0.0% | 0.0% |
| JPEG | quality 5 | 0.0% | 0.0% | 0.0% | 0.0% |

WER can exceed 100% when OCR inserts extra words. These results are a
controlled synthetic measurement, not a general accuracy claim: one font, one
image per condition, English only. Real screenshots, other fonts, unusual
symbols and mixed layouts will differ. Re-run it on your own corpus before
quoting numbers:

```bash
.venv/bin/python scripts/benchmark.py
```

The complete per-run output (including references, hypotheses and settings) is
in [`benchmarks/results.json`](benchmarks/results.json).

## How the pipeline keeps provenance separate

```
bytes ──► validation ──► enhancement variants ──► multi-pass OCR
                                                     │
                                                     ▼
                                            line fusion (confidence + agreement)
                                                     │
                          ┌──────────────────────────┼──────────────────────────┐
                          ▼                          ▼                          ▼
                   raw OCR text                 code view                  AI suggestions
                 source: "ocr"          source: "ocr+layout_geometry"   source: "ai_prediction"
```

- `ocr.text` is exactly what OCR produced (fused across passes).
- `code.text` adds geometric indentation and logged punctuation normalisation.
- `suggestions.suggestions[*]` are guesses with `applied: false`.
- `provenance` and `limitations` explain each stage in every report.

## Web interface

```bash
.venv/bin/blurx serve            # http://127.0.0.1:8000
.venv/bin/blurx serve --port 9000 --open
```

The server is designed for local use. It binds to `127.0.0.1` by default. If you
bind it beyond localhost, BlurX refuses to start unless you set an access key
(`BLURX_WEB_ACCESS_KEY`); `--allow-public` overrides that guard explicitly and
is not recommended. Flask debug mode is refused for non-localhost binds.

Jobs are stored under the data directory and deleted after
`web.job_ttl_hours` (default 24 hours). Upload size, file count and pixel count
are bounded by configuration. See [`SECURITY.md`](SECURITY.md) and
[`docs/PRIVACY.md`](docs/PRIVACY.md) for the threat model and retention.

API summary:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Workbench UI |
| `GET` | `/healthz` | Engine and storage health |
| `GET` | `/api/config` | Safe configuration subset and provider status |
| `POST` | `/api/analyze` | Multipart upload (`file` or `files`), returns per-file items |
| `GET` | `/api/jobs/<id>` | Stored report |
| `DELETE` | `/api/jobs/<id>` | Delete a job |
| `GET` | `/api/jobs/<id>/download/<kind>` | `text`, `code`, `json`, `markdown`, `suggestions` |
| `GET` | `/media/<id>/original.png` | Source image |
| `GET` | `/media/<id>/enhanced.png` | Enhanced preview |

To put the workbench on the internet, see [`docs/DEPLOY.md`](docs/DEPLOY.md)
and [`docs/FREE-HOSTING.md`](docs/FREE-HOSTING.md).

## Configuration

Configuration is resolved in this order (later wins):

1. Dataclass defaults
2. Optional TOML file: `--config`, `BLURX_CONFIG`, `./blurx.toml`,
   `./config/blurx.toml`, or `~/.config/blurx/config.toml`
3. Environment variables such as `BLURX_OCR_LANGUAGES`, `BLURX_AI_PROVIDER`,
   `BLURX_WEB_PORT`, `BLURX_PREPROCESSING_MAX_VARIANTS`

Copy the example to get started:

```bash
cp blurx.example.toml blurx.toml
```

Every value is validated at startup. Unknown options fail with an actionable
message instead of being ignored. The full resolved settings used for a run are
embedded in its JSON report.

## Documentation

| Document | Contents |
| --- | --- |
| [`docs/DEPLOY.md`](docs/DEPLOY.md) | Deploy to Render, Fly.io, a VPS or Docker |
| [`docs/FREE-HOSTING.md`](docs/FREE-HOSTING.md) | Free 24/7 hosting options and caveats |
| [`docs/MONEY.md`](docs/MONEY.md) | MIT licence, the optional Pro tier and pricing |
| [`docs/PRIVACY.md`](docs/PRIVACY.md) | What is stored, for how long, and how it is deleted |
| [`SECURITY.md`](SECURITY.md) | Threat model and hardening checklist |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Development setup, checks and contribution rules |
| [`CHANGELOG.md`](CHANGELOG.md) | Release history |

## Development

```bash
.venv/bin/python -m pytest            # full unit + integration suite
.venv/bin/python -m pytest -q tests/test_pipeline.py
.venv/bin/ruff check .
.venv/bin/mypy
.venv/bin/python scripts/make_samples.py
.venv/bin/python scripts/demo.py --ai heuristic --out demo-output
```

`scripts/demo.py` analyses the bundled samples with the same pipeline as the
CLI and web app, prints confidence/language/warnings, and can write artifacts.
See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the media-regeneration workflow and
the project layout.

## License

MIT. See [`LICENSE`](LICENSE).
