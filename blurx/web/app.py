"""Local Flask web interface for BlurX.

The server is intended for local use. It has no authentication, stores jobs in
a local data directory, and deletes them after a configurable TTL.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import (
    Flask,
    Response,
    g,
    jsonify,
    render_template,
    request,
    send_file,
    send_from_directory,
    url_for,
)
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from .. import __version__
from ..billing import (
    claim_license,
    completed_session,
    create_checkout_session,
    mint_license,
    parse_webhook_event,
    payments_configured,
    store_license,
    stripe_enabled,
    upi_payment_uri,
    upi_qr_svg,
    verify_license,
    verify_webhook_signature,
)
from ..config import (
    AppSettings,
    DISCLAIMER,
    SUPPORTED_EXTENSIONS,
    is_local_host,
    load_settings,
)
from ..errors import (
    AccessDeniedError,
    BlurXError,
    ConfigurationError,
    JobNotFoundError,
    ProviderError,
    RequestValidationError,
)
from ..io_utils import safe_filename, safe_stem
from ..logging_setup import configure_logging, get_logger, job_id_var
from ..ocr.tesseract_engine import installation_report
from ..pipeline import BlurXPipeline
from ..reconstruction import provider_statuses
from ..reporting import artifact_contents, render_markdown

logger = get_logger("web")

_JOB_ID = re.compile(r"^[0-9a-f]{32}$")
_MEDIA_FILES = {
    "original.png",
    "enhanced.png",
}
_DOWNLOADS = {
    "text": ("text.txt", "text/plain", "ocr.txt"),
    "code": ("code", "text/plain", None),
    "json": ("report.json", "application/json", "report.json"),
    "markdown": ("report.md", "text/markdown", "report.md"),
    "suggestions": ("suggestions.md", "text/markdown", "suggestions.md"),
}

_cleanup_lock = threading.Lock()
_last_cleanup = 0.0
_rate_lock = threading.Lock()
_rate_buckets: dict[str, list[float]] = {}

_LICENSE_HEADER = "X-BlurX-License"
_ACCESS_HEADER = "X-BlurX-Access-Key"


def _client_ip(settings: AppSettings) -> str:
    if settings.web.trust_proxy:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[0].strip() or "unknown"
    return request.remote_addr or "unknown"


def _path_is_public(path: str) -> bool:
    """Paths that stay reachable when an access key protects the instance."""
    if path in {
        "/",
        "/healthz",
        "/api/config",
        "/pricing",
        "/api/billing/upi",
        "/api/billing/upi.svg",
    }:
        return True
    if path.startswith("/static/"):
        return True
    if path == "/api/billing/webhook":
        return True
    return False


def _rate_limited(ip: str, limit: int) -> bool:
    """Simple per-IP sliding window limiter (in-process)."""
    if limit <= 0:
        return False
    now = time.time()
    cutoff = now - 60.0
    with _rate_lock:
        bucket = [stamp for stamp in _rate_buckets.get(ip, []) if stamp > cutoff]
        if len(bucket) >= limit:
            _rate_buckets[ip] = bucket
            return True
        bucket.append(now)
        _rate_buckets[ip] = bucket
        # Keep the map small on long-running public instances.
        if len(_rate_buckets) > 4096:
            stale = [
                key
                for key, stamps in _rate_buckets.items()
                if not stamps or stamps[-1] <= cutoff
            ]
            for key in stale:
                _rate_buckets.pop(key, None)
    return False


def create_app(settings: AppSettings | None = None) -> Flask:
    settings = settings or load_settings()
    if (
        not is_local_host(settings.web.host)
        and not settings.web.access_key
        and not settings.web.allow_public_bind
    ):
        raise ConfigurationError(
            "Refusing to bind beyond localhost without an access key.",
            hint=(
                "Set BLURX_WEB_ACCESS_KEY (recommended) or "
                "BLURX_WEB_ALLOW_PUBLIC_BIND=true if you really want an "
                "unauthenticated instance."
            ),
        )
    configure_logging(settings.log_level)

    app = Flask(
        __name__,
        static_folder="static",
        template_folder="templates",
    )
    if settings.web.trust_proxy:
        # One reverse proxy (cloudflared, nginx, Caddy) sits in front of the app.
        app.wsgi_app = ProxyFix(
            app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1
        )
    # The transport limit is the absolute cap; the per-tier limits are enforced
    # in the request handler so a license can raise them.
    max_request_mb = min(
        settings.web.max_request_mb,
        settings.web.pro_max_upload_mb * settings.web.pro_max_files,
    )
    max_request = max_request_mb * 1024 * 1024
    app.config.update(
        MAX_CONTENT_LENGTH=max_request,
        SECRET_KEY=settings.web.secret_key,
        JSON_SORT_KEYS=False,
        BLURX_SETTINGS=settings,
    )

    data_dir = settings.resolve_data_dir()
    jobs_dir = data_dir / "jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    app.config["BLURX_DATA_DIR"] = str(data_dir)
    app.config["BLURX_JOBS_DIR"] = str(jobs_dir)

    pipeline = BlurXPipeline(settings)

    def rate_limit_for(is_pro: bool) -> int:
        """Per-minute analysis limit for the caller's tier."""
        limit = settings.web.rate_limit_per_minute
        if not is_pro:
            return limit
        return limit * 5 if limit else 0

    @app.before_request
    def _before() -> None:
        g.request_started = time.perf_counter()
        g.request_id = uuid.uuid4().hex[:12]
        job_id_var.set(g.request_id)
        _maybe_cleanup(jobs_dir, settings.web.job_ttl_hours)
        g.license = verify_license(
            settings, request.headers.get(_LICENSE_HEADER) or request.args.get("license")
        )
        if settings.web.access_key and not _path_is_public(request.path):
            if _rate_limited(f"auth:{_client_ip(settings)}", 30):
                raise AccessDeniedError(
                    "Too many access-key attempts. Try again in a minute.",
                )
            supplied = (
                request.headers.get(_ACCESS_HEADER)
                or request.args.get("key")
                or request.form.get("access_key")
                or ""
            )
            supplied_bytes = supplied.strip().encode("utf-8")
            expected_bytes = settings.web.access_key.encode("utf-8")
            if not secrets.compare_digest(supplied_bytes, expected_bytes):
                raise AccessDeniedError(
                    "This instance requires an access key.",
                    hint="Send the key in the X-BlurX-Access-Key header or the 'key' field.",
                )

    @app.after_request
    def _after(response: Response) -> Response:
        response.headers["X-Request-Id"] = getattr(g, "request_id", "-")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'"
        )
        if request.path.startswith("/api/") or request.path == "/healthz":
            response.headers["Cache-Control"] = "no-store"
        if hasattr(g, "request_started"):
            logger.info(
                "%s %s -> %d in %.0fms",
                request.method,
                request.path,
                response.status_code,
                (time.perf_counter() - g.request_started) * 1000,
            )
        return response

    @app.teardown_request
    def _teardown(_exc) -> None:
        job_id_var.set("-")

    def _pricing_context() -> dict:
        """Everything the pricing blocks need, shared by / and /pricing."""
        billing = settings.billing
        return {
            "price_inr": billing.price_inr,
            "pro_days": billing.pro_days,
            "pro_amount_cents": billing.pro_amount_cents,
            "currency": billing.currency.upper(),
            "upi_configured": bool(billing.upi_id),
            "upi_id": billing.upi_id,
            "payee_name": billing.payee_name or billing.license_issuer,
            "payment_link": billing.payment_link,
            "contact_email": billing.contact_email,
            "support_url": billing.support_url,
            "stripe_ready": stripe_enabled(settings),
            "payments_configured": payments_configured(settings),
            "free_files": settings.web.max_files,
            "free_upload_mb": settings.web.max_upload_mb,
            "pro_files": settings.web.pro_max_files,
            "pro_upload_mb": settings.web.pro_max_upload_mb,
            "rate_limit": settings.web.rate_limit_per_minute,
        }

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            version=__version__,
            disclaimer=DISCLAIMER,
            max_upload_mb=settings.web.max_upload_mb,
            max_files=settings.web.max_files,
            allowed_extensions=",".join(sorted(SUPPORTED_EXTENSIONS)),
            billing_enabled=stripe_enabled(settings),
            **_pricing_context(),
        )

    @app.get("/pricing")
    def pricing():
        return render_template(
            "pricing.html",
            version=__version__,
            disclaimer=DISCLAIMER,
            issuer=settings.billing.license_issuer,
            **_pricing_context(),
        )

    @app.get("/api/billing/upi.svg")
    def billing_upi_svg():
        svg = upi_qr_svg(settings)
        return Response(
            svg,
            mimetype="image/svg+xml",
            headers={"Cache-Control": "public, max-age=300"},
        )

    @app.get("/api/billing/upi")
    def billing_upi_uri():
        return jsonify(
            {
                "uri": upi_payment_uri(settings),
                "amount_inr": settings.billing.price_inr,
                "payee": settings.billing.payee_name or settings.billing.license_issuer,
            }
        )

    @app.get("/healthz")
    def healthz():
        report = installation_report(settings.ocr.tesseract_cmd or None)
        return jsonify(
            {
                "status": "ok" if report["available"] else "degraded",
                "version": __version__,
                "tesseract": report,
                "data_dir_writable": _is_writable(data_dir),
            }
        )

    @app.get("/api/config")
    def api_config():
        payload = settings.public_dict()
        payload["providers"] = provider_statuses(settings.ai)
        payload["tesseract"] = installation_report(settings.ocr.tesseract_cmd or None)
        payload["disclaimer"] = DISCLAIMER
        return jsonify(payload)

    @app.get("/api/providers")
    def api_providers():
        return jsonify({"providers": provider_statuses(settings.ai)})

    @app.get("/api/session")
    def api_session():
        """Describe the current client: tier, limits and license state."""
        license_info = getattr(g, "license", None)
        tier = "pro" if license_info and license_info.pro else "free"
        max_files = settings.web.pro_max_files if tier == "pro" else settings.web.max_files
        max_upload_mb = (
            settings.web.pro_max_upload_mb if tier == "pro" else settings.web.max_upload_mb
        )
        return jsonify(
            {
                "tier": tier,
                "limits": {
                    "max_files": max_files,
                    "max_upload_mb": max_upload_mb,
                    "max_pixels": settings.web.max_pixels,
                    "rate_limit_per_minute": rate_limit_for(tier == "pro"),
                },
                "license": license_info.to_dict() if license_info else None,
                "requires_access_key": bool(settings.web.access_key),
                "billing_enabled": stripe_enabled(settings),
                "support_url": settings.billing.support_url,
            }
        )

    @app.post("/api/billing/checkout")
    def billing_checkout():
        """Create a Stripe Checkout session for the Pro plan."""
        payload = request.get_json(silent=True) or {}
        email = str(payload.get("email") or request.form.get("email") or "").strip()
        base = request.url_root.rstrip("/")
        try:
            session = create_checkout_session(
                settings,
                success_url=f"{base}/?checkout=success",
                cancel_url=f"{base}/?checkout=cancelled",
                client_email=email,
            )
        except ProviderError as exc:
            return jsonify({"error": exc.to_dict()}), exc.http_status
        return jsonify(session)

    @app.post("/api/billing/claim")
    def billing_claim():
        """Return the license issued to an email address after checkout."""
        payload = request.get_json(silent=True) or {}
        email = str(payload.get("email") or request.form.get("email") or "").strip()
        if not email:
            raise RequestValidationError("An email address is required.")
        if _rate_limited(_client_ip(settings), 10):
            raise RequestValidationError(
                "Too many license lookups. Try again in a minute.",
            )
        key = claim_license(settings, email)
        if not key:
            raise JobNotFoundError(
                "No license was found for that email address.",
                hint="If you just paid, the payment may still be processing.",
            )
        return jsonify({"license": key})

    @app.post("/api/billing/webhook")
    def billing_webhook():
        """Stripe webhook receiver. Issues a license for completed payments."""
        raw = request.get_data(cache=True)
        signature = request.headers.get("Stripe-Signature", "")
        if not verify_webhook_signature(
            raw, signature, settings.billing.stripe_webhook_secret
        ):
            raise AccessDeniedError("Invalid webhook signature.")
        event = parse_webhook_event(raw)
        session = completed_session(event)
        if session:
            email = str(session.get("customer_email") or session.get("customer_details", {}).get("email") or "")
            if not email:
                details = session.get("customer_details")
                if isinstance(details, dict):
                    email = str(details.get("email") or "")
            if email:
                key = mint_license(settings, email=email)
                store_license(settings, key, email)
                logger.info("Issued a Pro license for %s", email)
        return jsonify({"received": True})

    @app.post("/api/analyze")
    def analyze():
        files = request.files.getlist("file") + request.files.getlist("files")
        if not files:
            raise RequestValidationError(
                "No image was uploaded.",
                hint="Send one or more files in the 'file' field.",
            )
        license_info = getattr(g, "license", None)
        is_pro = bool(license_info and license_info.pro)
        max_files = settings.web.pro_max_files if is_pro else settings.web.max_files
        max_upload_mb = (
            settings.web.pro_max_upload_mb if is_pro else settings.web.max_upload_mb
        )
        if _rate_limited(_client_ip(settings), rate_limit_for(is_pro)):
            raise RequestValidationError(
                "Too many analyses from this address. Try again in a minute.",
                hint="A Pro license raises the per-minute limit.",
            )
        if len(files) > max_files:
            raise RequestValidationError(
                f"Too many files ({len(files)}); the limit is {max_files}."
            )

        mode = (request.form.get("mode") or "auto").strip().lower()
        if mode not in {"auto", "code", "document"}:
            raise RequestValidationError("mode must be auto, code or document.")
        provider = (request.form.get("ai_provider") or settings.ai.provider or "none").strip().lower()
        if provider not in {"none", "heuristic", "ollama"}:
            raise RequestValidationError("ai_provider must be none, heuristic or ollama.")
        languages_raw = request.form.get("languages")
        languages = None
        if languages_raw:
            languages = tuple(
                item.strip() for item in languages_raw.split(",") if item.strip()
            )
            if not languages:
                raise RequestValidationError("languages must not be empty.")

        max_bytes = max_upload_mb * 1024 * 1024
        items = []
        for storage in files:
            filename = safe_filename(storage.filename or "image")
            data = storage.read(max_bytes + 1)
            if len(data) > max_bytes:
                items.append(
                    {
                        "ok": False,
                        "filename": filename,
                        "error": {
                            "code": "image_too_large",
                            "message": f"File exceeds the {settings.web.max_upload_mb} MB limit.",
                        },
                    }
                )
                continue

            job_id = uuid.uuid4().hex
            job_dir = jobs_dir / job_id
            job_dir.mkdir(parents=True, exist_ok=False)
            try:
                result = pipeline.analyze_bytes(
                    data,
                    filename,
                    mode=mode,
                    ai_provider=provider,
                    languages=languages,
                    job_id=job_id,
                    max_bytes=max_bytes,
                )
                _persist_job(job_dir, result)
                payload = result.to_dict()
                items.append(
                    {
                        "ok": True,
                        "job_id": job_id,
                        "filename": filename,
                        "result": payload,
                        "urls": _job_urls(job_id, payload),
                    }
                )
            except BlurXError as exc:
                logger.info("Rejected %s: %s", filename, exc.message)
                shutil.rmtree(job_dir, ignore_errors=True)
                items.append(
                    {
                        "ok": False,
                        "filename": filename,
                        "error": exc.to_dict(),
                    }
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception("Unexpected analysis failure for %s", filename)
                shutil.rmtree(job_dir, ignore_errors=True)
                items.append(
                    {
                        "ok": False,
                        "filename": filename,
                        "error": {
                            "code": "processing_error",
                            "message": "The image could not be processed.",
                        },
                    }
                )
        return jsonify({"items": items})

    @app.get("/api/jobs/<job_id>")
    def get_job(job_id: str):
        report = _load_report(jobs_dir, job_id)
        return jsonify(
            {
                "job_id": job_id,
                "result": report,
                "urls": _job_urls(job_id, report),
            }
        )

    @app.delete("/api/jobs/<job_id>")
    def delete_job(job_id: str):
        job_dir = _job_directory(jobs_dir, job_id)
        if not job_dir.is_dir():
            raise JobNotFoundError("Job not found.")
        shutil.rmtree(job_dir, ignore_errors=True)
        return jsonify({"deleted": True, "job_id": job_id})

    @app.get("/api/jobs/<job_id>/download/<kind>")
    def download(job_id: str, kind: str):
        report = _load_report(jobs_dir, job_id)
        if kind not in _DOWNLOADS:
            raise JobNotFoundError("Unknown download type.")
        filename_template, mimetype, download_suffix = _DOWNLOADS[kind]
        job_dir = _job_directory(jobs_dir, job_id)
        if kind == "code":
            extension = str(report.get("code", {}).get("extension") or ".txt")
            stored = job_dir / f"code{extension}"
            download_name = f"{safe_stem(report['file']['filename'])}.code{extension}"
        else:
            stored = job_dir / filename_template
            download_name = f"{safe_stem(report['file']['filename'])}.{download_suffix}"
        if not stored.is_file():
            raise JobNotFoundError("Artifact not found.")
        return send_file(
            stored,
            mimetype=mimetype,
            as_attachment=True,
            download_name=download_name,
            max_age=0,
        )

    @app.get("/media/<job_id>/<path:filename>")
    def media(job_id: str, filename: str):
        if filename not in _MEDIA_FILES:
            raise JobNotFoundError("Media not found.")
        job_dir = _job_directory(jobs_dir, job_id, require_exists=True)
        return send_from_directory(job_dir, filename, max_age=3600)

    @app.errorhandler(BlurXError)
    def handle_blurx_error(exc: BlurXError):
        if request.path.startswith(("/api/", "/media/", "/healthz")):
            return jsonify({"error": exc.to_dict(), "request_id": getattr(g, "request_id", None)}), exc.http_status
        return (
            render_template(
                "error.html",
                error=exc,
                version=__version__,
                request_id=getattr(g, "request_id", None),
            ),
            exc.http_status,
        )

    @app.errorhandler(RequestEntityTooLarge)
    def handle_too_large(_exc: RequestEntityTooLarge):
        message = (
            f"Request exceeds the {settings.web.max_upload_mb} MB per-file limit "
            f"({settings.web.max_files} files max)."
        )
        return (
            jsonify(
                {
                    "error": {
                        "code": "request_too_large",
                        "message": message,
                        "hint": "Resize images or raise BLURX_WEB_MAX_UPLOAD_MB.",
                    }
                }
            ),
            413,
        )

    @app.errorhandler(404)
    def handle_404(_exc):
        if request.path.startswith(("/api/", "/media/")):
            return (
                jsonify(
                    {
                        "error": {
                            "code": "not_found",
                            "message": "Endpoint or job not found.",
                        }
                    }
                ),
                404,
            )
        return render_template("error.html", error=None, version=__version__, request_id=None), 404

    @app.errorhandler(HTTPException)
    def handle_http(exc: HTTPException):
        if request.path.startswith(("/api/", "/media/", "/healthz")):
            return (
                jsonify(
                    {
                        "error": {
                            "code": exc.name.lower().replace(" ", "_"),
                            "message": exc.description,
                        },
                        "request_id": getattr(g, "request_id", None),
                    }
                ),
                exc.code or 500,
            )
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):  # pragma: no cover - defensive
        logger.exception("Unhandled request failure")
        if request.path.startswith(("/api/", "/media/", "/healthz")):
            return (
                jsonify(
                    {
                        "error": {
                            "code": "internal_error",
                            "message": "An unexpected internal error occurred.",
                        },
                        "request_id": getattr(g, "request_id", None),
                    }
                ),
                500,
            )
        return (
            render_template(
                "error.html",
                error=BlurXError("An unexpected internal error occurred."),
                version=__version__,
                request_id=getattr(g, "request_id", None),
            ),
            500,
        )

    return app


def _job_directory(jobs_dir: Path, job_id: str, *, require_exists: bool = False) -> Path:
    if not _JOB_ID.match(job_id or ""):
        raise JobNotFoundError("Job not found.")
    job_dir = (jobs_dir / job_id).resolve()
    try:
        job_dir.relative_to(jobs_dir.resolve())
    except ValueError as exc:  # pragma: no cover - regex already blocks traversal
        raise JobNotFoundError("Job not found.") from exc
    if require_exists and not job_dir.is_dir():
        raise JobNotFoundError("Job not found.")
    return job_dir


def _load_report(jobs_dir: Path, job_id: str) -> dict:
    job_dir = _job_directory(jobs_dir, job_id, require_exists=True)
    report_path = job_dir / "report.json"
    if not report_path.is_file():
        raise JobNotFoundError("Job report not found.")
    try:
        return json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise JobNotFoundError("The stored report is unreadable.") from exc


def _persist_job(job_dir: Path, result) -> None:
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "original.png").write_bytes(result.original_png)
    (job_dir / "enhanced.png").write_bytes(result.enhanced_png)
    (job_dir / "report.json").write_bytes(artifact_contents(result, "json"))
    (job_dir / "text.txt").write_bytes(artifact_contents(result, "text"))
    (job_dir / "report.md").write_bytes(artifact_contents(result, "markdown"))
    extension = str(result.code.get("extension") or ".txt")
    (job_dir / f"code{extension}").write_bytes(artifact_contents(result, "code"))
    if result.suggestions.get("suggestions"):
        (job_dir / "suggestions.md").write_bytes(artifact_contents(result, "suggestions"))
    meta = {
        "job_id": result.job_id,
        "filename": result.filename,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "blurx_version": __version__,
    }
    (job_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _job_urls(job_id: str, payload: dict) -> dict:
    downloads = {
        "text": url_for("download", job_id=job_id, kind="text"),
        "code": url_for("download", job_id=job_id, kind="code"),
        "json": url_for("download", job_id=job_id, kind="json"),
        "markdown": url_for("download", job_id=job_id, kind="markdown"),
    }
    if payload.get("suggestions", {}).get("suggestions"):
        downloads["suggestions"] = url_for("download", job_id=job_id, kind="suggestions")
    return {
        "original": url_for("media", job_id=job_id, filename="original.png"),
        "enhanced": url_for("media", job_id=job_id, filename="enhanced.png"),
        "downloads": downloads,
    }


def _is_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".health-write"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _maybe_cleanup(jobs_dir: Path, ttl_hours: int) -> None:
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup < 300:
        return
    with _cleanup_lock:
        if now - _last_cleanup < 300:
            return
        _last_cleanup = now
        cutoff = now - ttl_hours * 3600
        try:
            for child in jobs_dir.iterdir():
                if not child.is_dir():
                    continue
                try:
                    if child.stat().st_mtime < cutoff:
                        shutil.rmtree(child, ignore_errors=True)
                except OSError:
                    continue
        except OSError:
            return
