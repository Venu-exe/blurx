# README media

These files are **real captures** of the BlurX application — not mock-ups and
not AI-generated footage. They are produced by:

```bash
pip install -e ".[media]"
.venv/bin/blurx serve --port 8232 &
.venv/bin/python scripts/capture_media.py   # screenshots + video frames
.venv/bin/python scripts/build_media.py     # mp4 + gif + poster
```

| File | What it shows |
| --- | --- |
| `blurx-demo.mp4` | Full walkthrough: web workbench → CLI → closing card (1280×800, ~33 s) |
| `blurx-demo.gif` | Lightweight inline preview used by the README |
| `blurx-demo-poster.png` | Poster frame for link previews |
| `01-workbench-home.png` | Landing page of the local workbench |
| `02-sample-selected.png` | A bundled sample queued for analysis |
| `03-result-ocr.png` | Raw OCR result with confidence, agreement and pass metadata |
| `04-result-code.png` | Code view with indentation rebuilt from geometry |
| `05-ai-guesses-tab.png` | The AI-guess panel, clearly labelled as predictions |
| `06-provenance-passes.png` | Expanded provenance, limitations and OCR pass table |
| `07-opaque-redaction-warning.png` | Critical warning for content hidden by an opaque bar |

The images contain synthetic sample text rendered locally with DejaVu fonts; no
third-party content is included.
