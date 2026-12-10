"""Optional monetisation: Pro licenses and Stripe Checkout.

BlurX is fully usable without this module. When a Stripe secret key is
configured the web app can sell a "Pro" license through Stripe Checkout;
licenses are self-contained signed tokens, so no database, no paid service and
no domain are required.

Two sales paths are supported:

1. **Self-serve** — Stripe Checkout (needs a Stripe account).
2. **Manual** — mint a key with ``blurx license create`` and deliver it
   yourself (for example after a bank transfer or UPI payment).

Licenses are HMAC-signed with a secret that is generated once and stored in the
data directory, so keys survive restarts.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import AppSettings, BillingSettings
from .errors import ProviderError, RequestValidationError
from .logging_setup import get_logger

logger = get_logger("billing")

_LICENSE_PREFIX = "BLRX1"
_STRIPE_API = "https://api.stripe.com/v1"
_WEBHOOK_TOLERANCE_SECONDS = 300
# Accept small clock differences between the issuer and the verifier. Expired
# keys get the same grace; future-issued keys are rejected beyond it.
_LICENSE_CLOCK_SKEW_SECONDS = 300
_MAX_LICENSE_LENGTH = 4096
_MAX_ENCODED_LENGTH = 2048


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(raw: str) -> bytes:
    # validate=True rejects characters outside the URL-safe alphabet instead of
    # silently discarding them, so a damaged key cannot decode to valid JSON.
    padding = "=" * (-len(raw) % 4)
    return base64.b64decode(raw + padding, altchars=b"-_", validate=True)


def resolve_license_secret(settings: AppSettings) -> str:
    """Return a stable signing secret, generating and persisting one if needed."""
    configured = settings.billing.license_secret.strip()
    if configured:
        return configured
    secret_file = settings.resolve_data_dir() / "license.secret"
    try:
        if secret_file.is_file():
            existing = secret_file.read_text(encoding="utf-8").strip()
            if existing:
                return existing
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_hex(32)
        fd = os.open(secret_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(generated)
        os.chmod(secret_file, 0o600)
        return generated
    except OSError:
        # Read-only data directory: fall back to an ephemeral secret. Licenses
        # then stop validating after a restart, which is safer than failing open.
        return secrets.token_hex(32)


@dataclass(frozen=True)
class License:
    """A verified license."""

    key: str
    email: str
    plan: str
    issued_at: int
    expires_at: int
    pro: bool

    @property
    def days_left(self) -> int:
        remaining = (self.expires_at - time.time()) / 86400
        return max(0, int(remaining + 0.999))

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan,
            "email": self.email,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "days_left": self.days_left,
            "pro": self.pro,
        }


def mint_license(
    settings: AppSettings,
    *,
    email: str,
    days: int | None = None,
    plan: str = "pro",
) -> str:
    """Create a signed license key."""
    email = (email or "").strip()
    if "@" not in email or len(email) < 5:
        raise RequestValidationError("A valid email address is required for a license.")
    lifetime = int(days if days is not None else settings.billing.pro_days)
    if lifetime < 1 or lifetime > 3650:
        raise RequestValidationError("License duration must be between 1 and 3650 days.")
    now = int(time.time())
    payload = {
        "email": email,
        "plan": plan,
        "issued": now,
        "expires": now + lifetime * 86400,
        "nonce": secrets.token_hex(4),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = _b64encode(raw)
    signature = _sign(encoded, resolve_license_secret(settings))
    return f"{_LICENSE_PREFIX}.{encoded}.{signature}"


def _sign(payload: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256)
    return _b64encode(digest.digest())


def _int_field(value: Any) -> int | None:
    """Accept only JSON integers (and integral floats); reject bools/strings."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def verify_license(settings: AppSettings, key: str | None) -> License | None:
    """Return a valid license, or ``None`` when the key is missing/invalid.

    The token is ``BLRX1.<payload>.<signature>``. The payload is URL-safe
    base64 JSON and the signature is an HMAC-SHA256 over the encoded payload.
    Every failure path returns ``None``: callers cannot distinguish a tampered
    key from an expired one, and malformed input cannot raise.
    """
    if not key:
        return None
    key = key.strip()
    if not key or len(key) > _MAX_LICENSE_LENGTH:
        return None
    parts = key.split(".")
    if len(parts) != 3 or parts[0] != _LICENSE_PREFIX:
        return None
    _, encoded, signature = parts
    if not encoded or not signature or len(encoded) > _MAX_ENCODED_LENGTH:
        return None
    try:
        encoded.encode("ascii")
    except UnicodeEncodeError:
        return None
    expected = _sign(encoded, resolve_license_secret(settings))
    # Compare bytes: hmac.compare_digest on str rejects non-ASCII input with a
    # TypeError, which an attacker could use to turn a bad key into a 500.
    if not hmac.compare_digest(expected.encode("ascii"), signature.encode("utf-8")):
        return None
    try:
        raw = _b64decode(encoded)
        if len(raw) > _MAX_ENCODED_LENGTH:
            return None
        payload = json.loads(raw)
    except (ValueError, binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    issued = _int_field(payload.get("issued"))
    expires = _int_field(payload.get("expires"))
    if issued is None or expires is None or expires <= issued:
        return None
    now = int(time.time())
    if issued > now + _LICENSE_CLOCK_SKEW_SECONDS:
        return None
    if expires < now - _LICENSE_CLOCK_SKEW_SECONDS:
        return None
    plan = str(payload.get("plan") or "pro").strip()[:32] or "pro"
    return License(
        key=key,
        email=str(payload.get("email") or "")[:320],
        plan=plan,
        issued_at=issued,
        expires_at=expires,
        pro=plan == "pro",
    )


# --------------------------------------------------------------------------
# Stripe
# --------------------------------------------------------------------------


def stripe_enabled(settings: AppSettings) -> bool:
    billing = settings.billing
    return bool(billing.enabled and billing.stripe_secret_key.strip())


def _stripe_post(settings: AppSettings, path: str, data: dict[str, Any]) -> dict:
    billing = settings.billing
    body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
    request = urllib.request.Request(
        f"{_STRIPE_API}/{path}",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {billing.stripe_secret_key.strip()}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise ProviderError(
            f"Stripe rejected the request (HTTP {exc.code}).",
            hint="Check the Stripe secret key and price configuration.",
            details={"detail": detail},
        ) from exc
    except urllib.error.URLError as exc:
        raise ProviderError(
            "Could not reach Stripe.",
            hint="Check the outbound network connection of the host.",
            details={"reason": str(exc.reason)},
        ) from exc
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ProviderError("Stripe returned a non-JSON response.") from exc
    if not isinstance(parsed, dict):
        raise ProviderError("Stripe returned an unexpected response.")
    return parsed


def create_checkout_session(
    settings: AppSettings,
    *,
    success_url: str,
    cancel_url: str,
    client_email: str = "",
) -> dict[str, Any]:
    """Create a Stripe Checkout session for the Pro plan."""
    if not stripe_enabled(settings):
        raise RequestValidationError(
            "Payments are not configured on this instance.",
            hint="Set BLURX_BILLING_ENABLED=true and BLURX_BILLING_STRIPE_SECRET_KEY.",
        )
    billing = settings.billing
    data: dict[str, Any] = {
        "mode": "payment",
        "success_url": success_url,
        "cancel_url": cancel_url,
        "client_reference_id": client_email or "",
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": billing.currency.lower(),
        "line_items[0][price_data][unit_amount]": str(billing.pro_amount_cents),
        "line_items[0][price_data][product_data][name]": f"{billing.license_issuer} Pro",
        "line_items[0][price_data][product_data][description]": (
            f"{billing.pro_days} days of Pro limits for the hosted BlurX workbench."
        ),
        "metadata[product]": "blurx-pro",
        "metadata[license_days]": str(billing.pro_days),
    }
    if client_email:
        data["customer_email"] = client_email
    session = _stripe_post(settings, "checkout/sessions", data)
    url = str(session.get("url") or "")
    if not url:
        raise ProviderError("Stripe did not return a checkout URL.")
    return {
        "id": str(session.get("id") or ""),
        "url": url,
        "amount_cents": billing.pro_amount_cents,
        "currency": billing.currency.lower(),
    }


def verify_webhook_signature(
    payload: bytes, signature_header: str, webhook_secret: str
) -> bool:
    """Validate a Stripe webhook signature (``t=...,v1=...``)."""
    if not signature_header or not webhook_secret:
        return False
    timestamp = ""
    signatures: list[str] = []
    for part in signature_header.split(","):
        name, _, value = part.partition("=")
        name = name.strip()
        value = value.strip()
        if name == "t":
            timestamp = value
        elif name == "v1":
            signatures.append(value)
    if not timestamp or not signatures:
        return False
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    if abs(int(time.time()) - sent_at) > _WEBHOOK_TOLERANCE_SECONDS:
        return False
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        f"{timestamp}.".encode("utf-8") + payload,
        hashlib.sha256,
    ).hexdigest()
    return any(hmac.compare_digest(expected, candidate) for candidate in signatures)


def parse_webhook_event(payload: bytes) -> dict[str, Any]:
    """Parse a Stripe webhook body into a dictionary."""
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RequestValidationError("The webhook body was not valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise RequestValidationError("The webhook body was not a JSON object.")
    return parsed


def completed_session(event: dict[str, Any]) -> dict[str, Any]:
    """Return the checkout session when the event is a completed payment."""
    if str(event.get("type") or "") != "checkout.session.completed":
        return {}
    session = event.get("data", {})
    if isinstance(session, dict):
        session = session.get("object", {})
    if not isinstance(session, dict):
        return {}
    return session


def store_license(settings: AppSettings, license_key: str, email: str) -> Path:
    """Persist an issued license so it can be claimed later by the buyer."""
    licenses_dir = settings.resolve_data_dir() / "licenses"
    licenses_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = secrets.token_hex(6)
    target = licenses_dir / f"{stamp}.json"
    payload = json.dumps({"license": license_key, "email": email}, indent=2)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
    os.chmod(target, 0o600)
    return target


def upi_payment_uri(settings: AppSettings, *, note: str = "BlurX Pro license") -> str:
    """Build a standard UPI intent URI for the configured seller.

    Encoding a UPI URI in a QR code lets any Indian UPI app (GPay, PhonePe,
    Paytm, bank apps) pay without a payment gateway, company or website.
    """
    billing = settings.billing
    if not billing.upi_id:
        raise RequestValidationError(
            "Direct payments are not configured on this instance.",
            hint="Set BLURX_BILLING_UPI_ID to your UPI ID (for example name@okhdfcbank).",
        )
    params = {
        "pa": billing.upi_id,
        "pn": billing.payee_name or billing.license_issuer,
        "am": f"{billing.price_inr:.2f}",
        "cu": "INR",
        "tn": note,
    }
    return "upi://pay?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def upi_qr_svg(settings: AppSettings) -> str:
    """Return the UPI intent as an inline SVG QR code.

    ``segno`` is a tiny pure-Python dependency; if it is missing we fall back
    to a clear error instead of shipping a broken image.
    """
    try:
        import segno  # type: ignore import-not-found
    except ImportError as exc:  # pragma: no cover - depends on install extra
        raise ProviderError(
            "QR generation is unavailable on this server.",
            hint="Install the optional dependency: pip install 'blurx[serve]'.",
        ) from exc
    uri = upi_payment_uri(settings)
    qr = segno.make(uri, error="m")
    svg = qr.svg_inline(scale=6, border=2, dark="#0b0f14", light="#ffffff")
    # svg_inline() omits the XML namespace because it targets HTML embedding.
    # The same markup is also served as a standalone image, where a browser
    # parses it as XML and needs the namespace to render at all.
    return svg.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ', 1)


def payments_configured(settings: AppSettings) -> bool:
    return bool(
        settings.billing.upi_id
        or settings.billing.payment_link
        or stripe_enabled(settings)
    )


def claim_license(settings: AppSettings, email: str) -> str | None:
    """Find the most recent license issued for an email address."""
    email = (email or "").strip().lower()
    if not email:
        return None
    licenses_dir = settings.resolve_data_dir() / "licenses"
    if not licenses_dir.is_dir():
        return None
    best: tuple[float, str] | None = None
    for candidate in licenses_dir.glob("*.json"):
        try:
            record = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        if str(record.get("email") or "").strip().lower() != email:
            continue
        key = str(record.get("license") or "")
        if not key:
            continue
        try:
            modified = candidate.stat().st_mtime
        except OSError:
            continue
        if best is None or modified > best[0]:
            best = (modified, key)
    return best[1] if best else None
