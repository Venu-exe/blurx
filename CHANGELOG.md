# Changelog

All notable changes to BlurX are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

Nothing yet.

## [1.0.0] — 2026-12-10

The first packaged release. BlurX remains MIT licensed and local-first: OCR,
enhancement and the web UI run on your own machine, with no paid API.

### Added

- Deterministic OpenCV enhancement variants, multi-variant Tesseract OCR, and
  confidence/agreement-aware line fusion.
- Separate provenance for raw OCR text (`ocr`), the derived code view
  (`ocr+layout_geometry`) and optional suggestions (`ai_prediction`). AI
  suggestions are never applied automatically.
- Code-aware analysis: language detection, geometric indentation, logged
  Unicode punctuation normalisation, bracket/string/comment balance checks, and
  low-confidence token review.
- A language-aware symbol audit that flags likely confusions such as `|`/`I`/`l`,
  `O`/`0`, Python block-header `;`, stray backticks, backslashes and near-miss
  keywords without rewriting the source text.
- Optional offline heuristic suggestions and an optional local Ollama provider
  with structural validation.
- A local Flask workbench with upload preview, OCR/code/suggestion tabs,
  confidence and pass tables, warnings, downloads and a job TTL.
- Pluggable OCR backends. Tesseract is the default; PaddleOCR is available
  through the optional `blurx[paddle]` extra and can run alongside Tesseract.
- `scripts/benchmark.py` and a synthetic code/prose benchmark covering Gaussian
  blur, pixelation and JPEG degradation. Results are published with the machine
  and tool versions used.
- CLI commands for single-image analysis, recursive batch runs, the web server,
  environment diagnostics and license minting.

### Security

- Upload limits are enforced on bytes, file count and decoded pixels. The pixel
  limit is checked against the image header before pixels are decoded.
- Job IDs, media names and download kinds are validated; upload filenames are
  sanitised.
- The optional shared access key is compared in constant time, with failed
  attempts rate limited.
- A non-localhost bind is refused without an access key or an explicit
  `--allow-public` / `BLURX_WEB_ALLOW_PUBLIC_BIND` override. Flask debug mode is
  refused off localhost.
- License tokens use HMAC-SHA256, validate issued/expiry timestamps, tolerate
  small clock skew, and reject malformed payloads without raising. License and
  secret files are written with `0600` permissions.
- Added `SECURITY.md` (threat model and hardening checklist) and
  `docs/PRIVACY.md` (storage, retention and deletion).

### Changed

- Reports include review reasons for suspicious code tokens and list every
  normalisation with its original and replacement character.
- `blurx doctor` reports the status of every configured OCR backend.

### Packaging

- PEP 639 project metadata, dynamic version from `blurx/version.py`, project
  URLs and a console-script entry point. `python -m build` produces an sdist and
  a wheel containing the web assets.
- Optional extras: `serve` (gunicorn), `paddle` (PaddleOCR) and `media`
  (Selenium capture scripts).
- CI runs tests on Python 3.11, 3.12 and 3.13, plus `ruff`, `mypy` and a wheel
  build/smoke test. Tagged releases publish a Docker image to GHCR.
- Added `CONTRIBUTING.md`, this changelog, and a documentation index in the
  README. Hosting, privacy and commercial notes live under `docs/`.

[Unreleased]: https://github.com/Venu-exe/blurx/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/Venu-exe/blurx/releases/tag/v1.0.0
