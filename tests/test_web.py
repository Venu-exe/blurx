"""Flask web API and job lifecycle."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from blurx.config import (
    AppSettings,
    BillingSettings,
    OCRSettings,
    PreprocessSettings,
    WebSettings,
)
from blurx.errors import ConfigurationError, JobNotFoundError
from blurx.web.app import _job_directory, create_app


def _settings(tmp_path, **web_overrides) -> AppSettings:
    return AppSettings(
        data_dir=str(tmp_path / "data"),
        log_level="ERROR",
        preprocessing=PreprocessSettings(max_variants=3, max_dimension=1600),
        ocr=OCRSettings(psm_modes=(6,), timeout_seconds=30.0),
        web=WebSettings(
            max_upload_mb=web_overrides.pop("max_upload_mb", 5),
            max_files=web_overrides.pop("max_files", 3),
            max_pixels=web_overrides.pop("max_pixels", 20_000_000),
        ),
    )


@pytest.fixture
def client(tmp_path):
    return create_app(_settings(tmp_path)).test_client()


def test_index_renders_without_external_assets(client):
    response = client.get("/")
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "BlurX" in body
    assert "What BlurX won" in body
    # No CDN dependencies: everything must be same-origin.
    assert "https://cdn" not in body
    assert "X-Content-Type-Options" in response.headers


def test_config_endpoint_is_safe(client):
    payload = client.get("/api/config").get_json()

    assert payload["max_upload_mb"] >= 1
    assert ".png" in payload["allowed_extensions"]
    assert len(payload["providers"]) == 3
    assert "secret_key" not in payload
    assert payload["disclaimer"]


def test_healthz_reports_engine(client):
    payload = client.get("/healthz").get_json()
    assert payload["status"] in {"ok", "degraded"}
    assert "tesseract" in payload


def test_analyze_upload_and_download_roundtrip(client, clean_code_png, require_tesseract):
    response = client.post(
        "/api/analyze",
        data={"file": (io.BytesIO(clean_code_png), "snippet.py"), "mode": "auto"},
        content_type="multipart/form-data",
    )
    payload = response.get_json()

    assert response.status_code == 200
    item = payload["items"][0]
    assert item["ok"] is True, item.get("error")
    job_id = item["job_id"]
    assert len(job_id) == 32

    result = item["result"]
    assert "calculate_total" in result["ocr"]["text"]
    assert result["ocr"]["source"] == "ocr"
    assert result["code"]["source"] == "ocr+layout_geometry"

    # Media and downloads are served from the job directory.
    assert client.get(item["urls"]["original"]).status_code == 200
    assert client.get(item["urls"]["enhanced"]).status_code == 200

    expected = {"text": ".txt", "code": ".py", "json": ".json", "markdown": ".md"}
    for kind, suffix in expected.items():
        download = client.get(item["urls"]["downloads"][kind])
        assert download.status_code == 200
        disposition = download.headers["Content-Disposition"]
        assert disposition.startswith("attachment")
        assert disposition.rstrip('"').endswith(suffix)

    assert client.get(f"/api/jobs/{job_id}").status_code == 200
    assert client.delete(f"/api/jobs/{job_id}").status_code == 200
    assert client.get(f"/api/jobs/{job_id}").status_code == 404


def test_analyze_rejects_missing_file(client):
    response = client.post("/api/analyze", data={}, content_type="multipart/form-data")
    payload = response.get_json()

    assert response.status_code == 400
    assert payload["error"]["code"] == "invalid_request"


def test_analyze_rejects_bad_mode_and_provider(client):
    for field, value in (("mode", "bogus"), ("ai_provider", "cloud")):
        response = client.post(
            "/api/analyze",
            data={"file": (io.BytesIO(b"x"), "x.png"), field: value},
            content_type="multipart/form-data",
        )
        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == "invalid_request"


def test_analyze_returns_per_file_error_for_invalid_image(client):
    response = client.post(
        "/api/analyze",
        data={"file": (io.BytesIO(b"not an image"), "bad.png")},
        content_type="multipart/form-data",
    )
    payload = response.get_json()

    # Multi-file uploads report failures per item instead of failing the batch.
    assert response.status_code == 200
    item = payload["items"][0]
    assert item["ok"] is False
    assert item["error"]["code"] == "invalid_image"


def test_unknown_job_and_download_are_404(client):
    fake = "0" * 32
    payload = client.get(f"/api/jobs/{fake}").get_json()
    assert payload["error"]["code"] == "job_not_found"
    assert client.get(f"/api/jobs/{fake}/download/text").status_code == 404

    payload = client.get(f"/api/jobs/{'f' * 32}/download/text").get_json()
    assert payload["error"]["code"] == "job_not_found"


def test_media_rejects_unknown_names(client):
    fake = "0" * 32
    assert client.get(f"/media/{fake}/report.json").status_code == 404


def test_access_key_is_required_when_configured(tmp_path):
    settings = _settings(tmp_path)
    settings = AppSettings(
        data_dir=settings.data_dir,
        log_level="ERROR",
        preprocessing=settings.preprocessing,
        ocr=settings.ocr,
        web=WebSettings(
            max_upload_mb=5,
            max_files=3,
            max_pixels=20_000_000,
            access_key="secret-key",
        ),
    )
    client = create_app(settings).test_client()

    # Static assets, the health check and pricing stay reachable for probes.
    assert client.get("/healthz").status_code == 200
    assert client.get("/").status_code == 200
    assert client.get("/pricing").status_code == 200

    denied = client.get("/api/session")
    assert denied.status_code == 401
    assert denied.get_json()["error"]["code"] == "access_required"

    allowed = client.get("/api/session", headers={"X-BlurX-Access-Key": "secret-key"})
    assert allowed.status_code == 200
    assert allowed.get_json()["requires_access_key"] is True


def test_access_key_comparison_handles_non_ascii_keys(tmp_path):
    settings = _settings(tmp_path)
    settings = AppSettings(
        data_dir=settings.data_dir,
        log_level="ERROR",
        preprocessing=settings.preprocessing,
        ocr=settings.ocr,
        web=WebSettings(
            max_upload_mb=5,
            max_files=3,
            max_pixels=20_000_000,
            access_key="clé-secrète",
        ),
    )
    client = create_app(settings).test_client()

    denied = client.get("/api/session", headers={"X-BlurX-Access-Key": "mauvaise-clé"})
    assert denied.status_code == 401
    assert denied.get_json()["error"]["code"] == "access_required"

    allowed = client.get("/api/session", headers={"X-BlurX-Access-Key": "clé-secrète"})
    assert allowed.status_code == 200


def test_public_bind_requires_a_key_or_explicit_override(tmp_path):
    base = _settings(tmp_path)
    public = AppSettings(
        data_dir=base.data_dir,
        log_level="ERROR",
        preprocessing=base.preprocessing,
        ocr=base.ocr,
        web=WebSettings(
            host="0.0.0.0",
            max_upload_mb=5,
            max_files=3,
            max_pixels=20_000_000,
        ),
    )
    with pytest.raises(ConfigurationError) as caught:
        create_app(public)
    assert "access key" in caught.value.message

    with_key = AppSettings(
        data_dir=public.data_dir,
        log_level="ERROR",
        preprocessing=public.preprocessing,
        ocr=public.ocr,
        web=WebSettings(
            host="0.0.0.0",
            access_key="key",
            max_upload_mb=5,
            max_files=3,
            max_pixels=20_000_000,
        ),
    )
    assert create_app(with_key) is not None

    overridden = AppSettings(
        data_dir=public.data_dir,
        log_level="ERROR",
        preprocessing=public.preprocessing,
        ocr=public.ocr,
        web=WebSettings(
            host="0.0.0.0",
            allow_public_bind=True,
            max_upload_mb=5,
            max_files=3,
            max_pixels=20_000_000,
        ),
    )
    assert create_app(overridden) is not None


def test_job_paths_reject_traversal(tmp_path):
    with pytest.raises(JobNotFoundError):
        _job_directory(tmp_path, "../etc")
    with pytest.raises(JobNotFoundError):
        _job_directory(tmp_path, "a" * 31 + "/")


def test_upi_intent_stays_public_behind_an_access_key(tmp_path):
    settings = _settings(tmp_path)
    settings = AppSettings(
        data_dir=settings.data_dir,
        log_level="ERROR",
        preprocessing=settings.preprocessing,
        ocr=settings.ocr,
        web=WebSettings(
            max_upload_mb=5,
            max_files=3,
            max_pixels=20_000_000,
            access_key="secret-key",
        ),
        billing=BillingSettings(upi_id="seller@okhdfcbank", price_inr=199),
    )
    client = create_app(settings).test_client()

    intent = client.get("/api/billing/upi")
    assert intent.status_code == 200
    assert intent.get_json()["amount_inr"] == 199
    assert client.get("/api/billing/upi.svg").status_code == 200


def test_license_key_unlocks_pro_limits(tmp_path):
    from blurx.billing import mint_license

    settings = _settings(tmp_path)
    settings = AppSettings(
        data_dir=settings.data_dir,
        log_level="ERROR",
        preprocessing=settings.preprocessing,
        ocr=settings.ocr,
        web=WebSettings(max_upload_mb=5, max_files=3, max_pixels=20_000_000),
    )
    client = create_app(settings).test_client()
    key = mint_license(settings, email="buyer@example.com", days=30)

    free = client.get("/api/session").get_json()
    assert free["tier"] == "free"
    assert free["limits"]["max_files"] == 3

    pro = client.get("/api/session", headers={"X-BlurX-License": key}).get_json()
    assert pro["tier"] == "pro"
    assert pro["limits"]["max_files"] == settings.web.pro_max_files
    assert pro["license"]["email"] == "buyer@example.com"


def test_checkout_is_rejected_when_billing_is_not_configured(client):
    response = client.post("/api/billing/checkout", json={"email": "a@b.com"})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_request"


def test_rate_limit_blocks_repeated_analyses(tmp_path, monkeypatch):
    import blurx.web.app as web_app

    monkeypatch.setattr(web_app, "_rate_buckets", {})

    assert web_app._rate_limited("203.0.113.9", 2) is False
    assert web_app._rate_limited("203.0.113.9", 2) is False
    assert web_app._rate_limited("203.0.113.9", 2) is True
    # A different address has its own bucket.
    assert web_app._rate_limited("198.51.100.4", 2) is False
    # A zero limit disables rate limiting entirely.
    assert web_app._rate_limited("203.0.113.10", 0) is False


def test_expired_jobs_are_cleaned_up(tmp_path, monkeypatch):
    import os
    import time

    import blurx.web.app as web_app

    settings = _settings(tmp_path)
    jobs = tmp_path / "data" / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    old_job = jobs / ("a" * 32)
    old_job.mkdir()
    (old_job / "report.json").write_text("{}", encoding="utf-8")
    old_time = time.time() - 30 * 3600
    os.utime(old_job, (old_time, old_time))

    fresh_job = jobs / ("b" * 32)
    fresh_job.mkdir()

    monkeypatch.setattr(web_app, "_last_cleanup", 0.0)
    client = create_app(settings).test_client()
    assert client.get("/healthz").status_code == 200

    assert not old_job.exists()
    assert fresh_job.exists()


def test_request_entity_too_large(tmp_path):
    settings = _settings(tmp_path, max_upload_mb=1, max_files=1)
    settings = AppSettings(
        data_dir=settings.data_dir,
        log_level="ERROR",
        preprocessing=settings.preprocessing,
        ocr=settings.ocr,
        web=WebSettings(
            max_upload_mb=1,
            max_files=1,
            max_pixels=20_000_000,
            max_request_mb=1,
        ),
    )
    app = create_app(settings)
    client = app.test_client()

    response = client.post(
        "/api/analyze",
        data=b"x" * (1024 * 1024 + 64),
        content_type="multipart/form-data",
    )
    payload = response.get_json()

    assert response.status_code == 413
    assert payload["error"]["code"] == "request_too_large"


def test_file_over_the_per_file_limit_is_reported_per_item(tmp_path):
    settings = _settings(tmp_path, max_upload_mb=1, max_files=2)
    client = create_app(settings).test_client()

    response = client.post(
        "/api/analyze",
        data={"file": (io.BytesIO(b"x" * (1024 * 1024 + 512)), "big.png")},
        content_type="multipart/form-data",
    )
    payload = response.get_json()

    assert response.status_code == 200
    item = payload["items"][0]
    assert item["ok"] is False
    assert item["error"]["code"] == "image_too_large"


def test_generated_images_are_png_encoded(client, clean_code_png, require_tesseract):
    item = client.post(
        "/api/analyze",
        data={"file": (io.BytesIO(clean_code_png), "snippet.png")},
        content_type="multipart/form-data",
    ).get_json()["items"][0]

    media = client.get(item["urls"]["original"])
    Image.open(io.BytesIO(media.data)).verify()


def test_pricing_page_sells_the_pro_tier(client):
    response = client.get("/pricing")
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Claim your license" in body
    assert "No subscription" in body
    assert "How the key works" in body


def test_pricing_page_shows_a_upi_qr_when_configured(tmp_path):
    settings = AppSettings(
        data_dir=str(tmp_path / "data"),
        log_level="ERROR",
        billing=BillingSettings(
            upi_id="seller@okhdfcbank",
            payee_name="Venu",
            price_inr=199,
            contact_email="seller@example.com",
        ),
    )
    client = create_app(settings).test_client()

    page = client.get("/pricing")
    body = page.get_data(as_text=True)
    assert page.status_code == 200
    assert "seller@okhdfcbank" in body
    assert "/api/billing/upi.svg" in body

    qr = client.get("/api/billing/upi.svg")
    assert qr.status_code == 200
    assert qr.mimetype == "image/svg+xml"
    assert qr.data.startswith(b"<svg")

    intent = client.get("/api/billing/upi").get_json()
    assert "pa=seller%40okhdfcbank" in intent["uri"]
    assert intent["amount_inr"] == 199


def test_upi_qr_is_unavailable_without_configuration(client):
    response = client.get("/api/billing/upi.svg")
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_request"


def test_pricing_is_reachable_from_the_header_not_only_the_footer(client):
    body = client.get("/").get_data(as_text=True)

    # A visible header button: people do not scroll to the footer.
    assert 'class="nav-cta" href="/pricing"' in body
    assert 'aria-label="Pricing and Pro license"' in body
    # The tier badge doubles as an upgrade link.
    assert 'class="tier-badge" id="tier-badge" href="/pricing"' in body
    assert body.count('href="/pricing"') >= 2


def test_the_front_page_sells_pro_with_the_qr_inline(tmp_path):
    settings = _settings(tmp_path)
    settings = AppSettings(
        data_dir=settings.data_dir,
        log_level="ERROR",
        preprocessing=settings.preprocessing,
        ocr=settings.ocr,
        web=settings.web,
        billing=BillingSettings(
            upi_id="seller@okhdfcbank",
            payee_name="Venu",
            price_inr=199,
            contact_email="seller@example.com",
        ),
    )
    body = create_app(settings).test_client().get("/").get_data(as_text=True)

    # The plans must be visible without navigating anywhere.
    assert 'id="plans"' in body
    assert "₹199" in body
    assert "/api/billing/upi.svg" in body
    assert "Scan to pay" in body
    assert "seller@example.com" in body
    assert "60" in body  # the Pro per-image limit


def test_the_front_page_degrades_cleanly_without_payments(client):
    body = client.get("/").get_data(as_text=True)

    assert 'id="plans"' in body
    assert "/api/billing/upi.svg" not in body
    assert "See how licensing works" in body
