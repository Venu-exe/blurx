# Privacy

BlurX runs on infrastructure you control. It does not send images or extracted
text to the BlurX project. This note describes the local web workbench; the CLI
only writes to the output directory you choose.

## What is stored

When you analyse an image through the web UI, BlurX writes a job directory
under the data directory (`BLURX_DATA_DIR`, default `.blurx-data/`):

| File | Contents |
| --- | --- |
| `original.png` | The uploaded image, EXIF-normalised |
| `enhanced.png` | The processed preview |
| `text.txt` | Fused OCR text |
| `code.<ext>` | Derived code view (OCR + layout geometry) |
| `report.json` / `report.md` | Full result, warnings, provenance and any suggestions |
| `suggestions.md` | Only when a suggestion provider produced output |
| `meta.json` | Job ID, original filename, timestamp and BlurX version |

The app also writes application logs (request paths, status, job IDs and
errors) and, if you sell licenses, license records under `licenses/`.

Interactive deletion is available with `DELETE /api/jobs/<job_id>`.

## How long it is kept

- Jobs are deleted after `BLURX_WEB_JOB_TTL_HOURS` (default 24 hours). Cleanup
  runs opportunistically at most every five minutes while the server is
  handling requests.
- Deleting a job removes its directory, including both images and the report.
- Logs and license records are not covered by the job TTL. Rotate logs at the
  host level. Keep license records only as long as you need them for support
  and accounting.
- On an ephemeral container (Render free tier, a temporary VM), the data
  directory disappears on redeploy. A persistent volume keeps it until you
  delete it.

## What leaves the machine

- **OCR and image processing:** local (Tesseract, OpenCV, Pillow, optional
  PaddleOCR). PaddleOCR may download its model weights on first use; check its
  cache location before running it on an air-gapped machine.
- **Heuristic suggestions:** local code, no network access.
- **Ollama suggestions:** sent to the Ollama URL in your configuration. Default
  is `http://127.0.0.1:11434`; if you point it at a remote server, that server
  sees the extracted text.
- **Payments:** if Stripe is enabled, the buyer's email and payment metadata go
  to Stripe. UPI payments are handled by the buyer's payment app. BlurX stores
  only the license key and email you already need for support.
- **Hosting:** your web host and any reverse proxy see uploads and responses in
  transit, exactly like any other web application. Use HTTPS.

## Access keys in URLs

The access key can be passed as `?key=...`, but query strings are more likely to
appear in proxy logs, browser history and referrers. Prefer the
`X-BlurX-Access-Key` header or the form field. BlurX sets `Referrer-Policy:
no-referrer` and `Cache-Control: no-store` on API responses, but it cannot
control logs outside the app.

## Deleting everything

Stop the server, then delete the data directory (and any volume that held it).
If licenses were issued, revoke the license signing secret or stop honouring
old keys; deleting local records does not invalidate a key that a customer
already has.
