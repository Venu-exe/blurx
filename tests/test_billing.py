"""Licenses, Stripe helpers and the monetisation path."""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest

from blurx.billing import (
    claim_license,
    completed_session,
    create_checkout_session,
    mint_license,
    parse_webhook_event,
    resolve_license_secret,
    payments_configured,
    store_license,
    stripe_enabled,
    upi_payment_uri,
    upi_qr_svg,
    verify_license,
    verify_webhook_signature,
)
from blurx.config import AppSettings, BillingSettings
from blurx.errors import RequestValidationError


def _settings(tmp_path, **billing_overrides) -> AppSettings:
    return AppSettings(
        data_dir=str(tmp_path / "data"),
        log_level="ERROR",
        billing=BillingSettings(**billing_overrides),
    )


def test_minted_license_verifies(tmp_path):
    settings = _settings(tmp_path)
    key = mint_license(settings, email="buyer@example.com", days=30)

    license_info = verify_license(settings, key)
    assert license_info is not None
    assert license_info.email == "buyer@example.com"
    assert license_info.plan == "pro"
    assert license_info.pro is True
    assert license_info.days_left in (29, 30)


def test_license_requires_a_valid_email(tmp_path):
    settings = _settings(tmp_path)
    with pytest.raises(RequestValidationError):
        mint_license(settings, email="not-an-email")


def test_tampered_license_is_rejected(tmp_path):
    settings = _settings(tmp_path)
    key = mint_license(settings, email="buyer@example.com", days=10)
    prefix, payload, signature = key.split(".")
    tampered = f"{prefix}.{payload}.{signature[:-2]}xx"

    assert verify_license(settings, tampered) is None
    assert verify_license(settings, "nonsense") is None
    assert verify_license(settings, "") is None


def test_expired_license_is_rejected(tmp_path):
    settings = _settings(tmp_path)
    key = mint_license(settings, email="buyer@example.com", days=1)
    assert verify_license(settings, key) is not None

    # Move the expiry into the past by re-signing with the same secret.
    import base64

    payload = json.loads(
        base64.urlsafe_b64decode(key.split(".")[1] + "==").decode("utf-8")
    )
    payload["expires"] = int(time.time()) - 10
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    secret = resolve_license_secret(settings)
    digest = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).digest()
    signature = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    expired = f"BLRX1.{encoded}.{signature}"

    assert verify_license(settings, expired) is None


def test_license_secret_is_stable_across_calls(tmp_path):
    settings = _settings(tmp_path)
    first = resolve_license_secret(settings)
    second = resolve_license_secret(settings)
    assert first == second
    assert (tmp_path / "data" / "license.secret").is_file()


def test_explicit_license_secret_wins(tmp_path):
    settings = _settings(tmp_path, license_secret="fixed-secret")
    assert resolve_license_secret(settings) == "fixed-secret"


def test_stripe_is_disabled_without_configuration(tmp_path):
    settings = _settings(tmp_path)
    assert stripe_enabled(settings) is False
    with pytest.raises(RequestValidationError):
        create_checkout_session(
            settings, success_url="https://x/s", cancel_url="https://x/c"
        )


def test_stripe_enabled_with_secret_key(tmp_path):
    settings = _settings(tmp_path, enabled=True, stripe_secret_key="sk_test_123")
    assert stripe_enabled(settings) is True


def test_webhook_signature_validation(tmp_path):
    payload = json.dumps({"type": "checkout.session.completed"}).encode("utf-8")
    secret = "whsec_test"
    timestamp = int(time.time())
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()

    assert verify_webhook_signature(payload, f"t={timestamp},v1={digest}", secret) is True
    assert verify_webhook_signature(payload, f"t={timestamp},v1=bad", secret) is False
    assert verify_webhook_signature(payload, "", secret) is False
    # A stale timestamp is rejected even with a correct signature.
    old = timestamp - 10_000
    old_digest = hmac.new(
        secret.encode(), f"{old}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    assert verify_webhook_signature(payload, f"t={old},v1={old_digest}", secret) is False


def test_parse_webhook_event_and_completed_session():
    event = parse_webhook_event(
        json.dumps(
            {
                "type": "checkout.session.completed",
                "data": {"object": {"customer_email": "buyer@example.com"}},
            }
        ).encode("utf-8")
    )
    session = completed_session(event)
    assert session["customer_email"] == "buyer@example.com"

    other = parse_webhook_event(json.dumps({"type": "ping"}).encode("utf-8"))
    assert completed_session(other) == {}


def test_issued_license_can_be_claimed_by_email(tmp_path):
    settings = _settings(tmp_path)
    key = mint_license(settings, email="Buyer@Example.com", days=30)
    store_license(settings, key, "Buyer@Example.com")

    assert claim_license(settings, "buyer@example.com") == key
    assert claim_license(settings, "someone-else@example.com") is None
    assert claim_license(settings, "") is None


def test_upi_intent_encodes_payee_and_amount(tmp_path):
    settings = _settings(
        tmp_path, upi_id="seller@okhdfcbank", payee_name="Venu", price_inr=199
    )

    uri = upi_payment_uri(settings)

    assert uri.startswith("upi://pay?")
    assert "pa=seller%40okhdfcbank" in uri
    assert "pn=Venu" in uri
    assert "am=199.00" in uri
    assert "cu=INR" in uri
    assert payments_configured(settings) is True


def test_upi_qr_is_a_self_contained_svg(tmp_path):
    settings = _settings(tmp_path, upi_id="seller@okhdfcbank", price_inr=99)

    svg = upi_qr_svg(settings)

    assert svg.startswith("<svg")
    # Served as a standalone image, so the namespace is mandatory.
    assert 'xmlns="http://www.w3.org/2000/svg"' in svg
    assert "upi" not in svg  # the payload is encoded, not echoed as text
    assert len(svg) > 500


def test_upi_is_optional(tmp_path):
    settings = _settings(tmp_path)
    assert payments_configured(settings) is False
    with pytest.raises(RequestValidationError):
        upi_payment_uri(settings)
