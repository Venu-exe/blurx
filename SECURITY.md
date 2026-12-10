# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 1.x | Yes |

Security fixes land on the default branch and in the next release. Older
snapshots are not maintained.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting on
<https://github.com/Venu-exe/blurx/security/advisories/new>. Do not open a
public issue for an unpatched vulnerability. Include the version, the command
or HTTP request, and the smallest image or configuration that reproduces it.
You will get an acknowledgement and a fix or mitigation plan; there is no paid
bug bounty.

## Threat model

BlurX is a **local-first** tool. The CLI trusts the local user. The web server
is a convenience front end for that same machine, not a multi-tenant service.

- **No login system.** The optional shared access key
  (`BLURX_WEB_ACCESS_KEY`) gates everything except the landing page, pricing,
  static files, `/healthz`, `/api/config` and the billing endpoints. It is a
  single shared secret, not per-user accounts.
- **Binding beyond localhost is refused** unless an access key is configured or
  the operator explicitly sets `BLURX_WEB_ALLOW_PUBLIC_BIND=true` (or passes
  `blurx serve --allow-public`). Flask debug mode is refused for non-localhost
  binds because the Werkzeug debugger executes code.
- **Data at rest is not encrypted.** Uploads, previews, OCR text and reports are
  written as ordinary files under the data directory. Use full-disk encryption
  or a private volume if the host is shared.
- **Uploads are bounded** by bytes, file count, decoded pixel count and
  request size. The pixel limit is checked from the image header **before**
  pixels are decoded, so a small compressed file cannot expand into a huge
  canvas. Pillow's decompression-bomb guard is also enabled.
- **Paths are not taken from users.** Job IDs must match 32 hex characters, media
  filenames are an allow-list, and download kinds are fixed. Upload filenames
  are sanitised before storage or display.
- **Rate limits** are in-process and per IP for analysis, license claims and
  access-key attempts. They reset on restart and do not coordinate across
  gunicorn workers or hosts. Put a real limiter at the proxy if you need a
  hard guarantee.
- **Proxy trust is opt-in.** `BLURX_WEB_TRUST_PROXY=true` makes the app believe
  `X-Forwarded-For`; only enable it when a proxy you control strips and sets
  that header, otherwise clients can spoof their rate-limit identity.
- **OCR, OpenCV, Pillow and Tesseract are native parsers.** Treat unknown image
  files as untrusted input and keep those packages patched.

## Hardening checklist for a shared instance

1. Set a long random `BLURX_WEB_ACCESS_KEY` and remove any
   `BLURX_WEB_ALLOW_PUBLIC_BIND` override.
2. Terminate TLS in front of the app (Caddy, nginx, a cloud load balancer).
3. Keep `BLURX_WEB_HOST=0.0.0.0` in the container so the startup guard can see
   the bind, and keep the access key set.
4. Lower `BLURX_WEB_MAX_UPLOAD_MB`, `BLURX_WEB_MAX_PIXELS` and
   `BLURX_WEB_RATE_LIMIT_PER_MINUTE` to what the machine can actually handle.
5. Set `BLURX_WEB_JOB_TTL_HOURS` and make the data directory a private volume.
6. Protect `BLURX_BILLING_LICENSE_SECRET`: anyone who has it can mint licenses.
7. Do not expose the optional Ollama port; BlurX talks to it over localhost by
   default.

See [`docs/PRIVACY.md`](docs/PRIVACY.md) for what is stored, retention and
deletion.
