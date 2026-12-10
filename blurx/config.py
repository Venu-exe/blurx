"""Typed, validated configuration for BlurX.

Configuration is resolved in this order (later wins):

1. Dataclass defaults
2. Optional TOML file (``--config``, ``BLURX_CONFIG``, ``./blurx.toml``,
   ``./config/blurx.toml`` or ``~/.config/blurx/config.toml``)
3. Environment variables named ``BLURX_<SECTION>_<FIELD>``

Every value is validated on construction so a bad configuration fails at
startup with an actionable error instead of halfway through an OCR run.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import Any, cast, get_args, get_origin, get_type_hints

from .errors import ConfigurationError

TRUE_VALUES = {"1", "true", "yes", "on", "y"}
FALSE_VALUES = {"0", "false", "no", "off", "n"}

CONFIG_FILENAME = "blurx.toml"


@dataclass(frozen=True)
class PreprocessSettings:
    """Image enhancement knobs. All operations are deterministic and local."""

    upscale_factor: float = 2.0
    max_dimension: int = 3200
    denoise: bool = True
    denoise_strength: int = 7
    clahe: bool = True
    clahe_clip: float = 2.2
    clahe_grid: int = 8
    unsharp_amount: float = 1.1
    unsharp_radius: float = 1.2
    deblur: str = "unsharp"  # unsharp | wiener | richardson_lucy | none
    wiener_kernel: int = 9
    wiener_angle: float = 0.0
    wiener_snr: float = 0.008
    rl_iterations: int = 10
    deskew: bool = True
    adaptive_block: int = 31
    adaptive_c: int = 11
    max_variants: int = 7

    def __post_init__(self) -> None:
        if not 1.0 <= self.upscale_factor <= 6.0:
            raise ConfigurationError("preprocessing.upscale_factor must be between 1.0 and 6.0")
        if not 256 <= self.max_dimension <= 20000:
            raise ConfigurationError("preprocessing.max_dimension must be between 256 and 20000")
        if not 1 <= self.denoise_strength <= 40:
            raise ConfigurationError("preprocessing.denoise_strength must be between 1 and 40")
        if not 0.1 <= self.clahe_clip <= 20.0:
            raise ConfigurationError("preprocessing.clahe_clip must be between 0.1 and 20.0")
        if not 2 <= self.clahe_grid <= 32:
            raise ConfigurationError("preprocessing.clahe_grid must be between 2 and 32")
        if not 0.0 <= self.unsharp_amount <= 5.0:
            raise ConfigurationError("preprocessing.unsharp_amount must be between 0 and 5")
        if not 0.1 <= self.unsharp_radius <= 10.0:
            raise ConfigurationError("preprocessing.unsharp_radius must be between 0.1 and 10")
        if self.deblur not in {"unsharp", "wiener", "richardson_lucy", "none"}:
            raise ConfigurationError(
                "preprocessing.deblur must be one of: unsharp, wiener, richardson_lucy, none"
            )
        if not 3 <= self.wiener_kernel <= 51:
            raise ConfigurationError("preprocessing.wiener_kernel must be between 3 and 51")
        if not 1 <= self.rl_iterations <= 60:
            raise ConfigurationError("preprocessing.rl_iterations must be between 1 and 60")
        if self.adaptive_block < 3 or self.adaptive_block % 2 == 0:
            raise ConfigurationError("preprocessing.adaptive_block must be an odd number >= 3")
        if not 3 <= self.max_variants <= 12:
            raise ConfigurationError("preprocessing.max_variants must be between 3 and 12")


@dataclass(frozen=True)
class OCRSettings:
    languages: tuple[str, ...] = ("eng",)
    psm_modes: tuple[int, ...] = (6, 3)
    oem: int = 3
    timeout_seconds: float = 45.0
    low_confidence: float = 60.0
    keep_empty_passes: bool = False
    tesseract_cmd: str = ""
    # Tesseract is the default and the only backend installed by the core
    # package. "paddle" requires the optional extra: pip install "blurx[paddle]".
    backends: tuple[str, ...] = ("tesseract",)
    paddle_lang: str = "en"
    paddle_use_gpu: bool = False

    def __post_init__(self) -> None:
        if not self.languages:
            raise ConfigurationError("ocr.languages must contain at least one language")
        if not self.backends:
            raise ConfigurationError("ocr.backends must contain at least one backend")
        unknown = sorted(set(self.backends) - {"tesseract", "paddle"})
        if unknown:
            raise ConfigurationError(
                "ocr.backends must be one of: tesseract, paddle; "
                f"got {', '.join(unknown)}"
            )
        for psm in self.psm_modes:
            if not 0 <= psm <= 13:
                raise ConfigurationError(f"ocr.psm_modes contains invalid value {psm} (0-13)")
        if not 0 <= self.oem <= 3:
            raise ConfigurationError("ocr.oem must be between 0 and 3")
        if not 1.0 <= self.timeout_seconds <= 600.0:
            raise ConfigurationError("ocr.timeout_seconds must be between 1 and 600")
        if not 0.0 <= self.low_confidence <= 100.0:
            raise ConfigurationError("ocr.low_confidence must be between 0 and 100")
        if not self.paddle_lang.strip():
            raise ConfigurationError("ocr.paddle_lang must not be empty")


@dataclass(frozen=True)
class FusionSettings:
    min_similarity: float = 0.72
    confidence_margin: float = 1.5
    agreement_similarity: float = 0.90

    def __post_init__(self) -> None:
        for name, value in (
            ("min_similarity", self.min_similarity),
            ("agreement_similarity", self.agreement_similarity),
        ):
            if not 0.1 <= value <= 1.0:
                raise ConfigurationError(f"fusion.{name} must be between 0.1 and 1.0")
        if not 0.0 <= self.confidence_margin <= 50.0:
            raise ConfigurationError("fusion.confidence_margin must be between 0 and 50")


@dataclass(frozen=True)
class CodeSettings:
    enabled: bool = True
    indent_width: int = 4
    indent_unit: str = "spaces"  # spaces | tabs
    max_indent: int = 60
    normalize_unicode_punctuation: bool = True
    detect_language: bool = True

    def __post_init__(self) -> None:
        if not 1 <= self.indent_width <= 12:
            raise ConfigurationError("code.indent_width must be between 1 and 12")
        if self.indent_unit not in {"spaces", "tabs"}:
            raise ConfigurationError("code.indent_unit must be 'spaces' or 'tabs'")
        if not 0 <= self.max_indent <= 200:
            raise ConfigurationError("code.max_indent must be between 0 and 200")


@dataclass(frozen=True)
class AISettings:
    """Contextual reconstruction. Disabled by default; never auto-applied."""

    provider: str = "none"  # none | heuristic | ollama
    uncertainty_threshold: float = 60.0
    max_suggestions: int = 25
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5-coder:7b"
    ollama_timeout: float = 90.0
    max_context_lines: int = 6

    def __post_init__(self) -> None:
        if self.provider not in {"none", "heuristic", "ollama"}:
            raise ConfigurationError("ai.provider must be one of: none, heuristic, ollama")
        if not 0.0 <= self.uncertainty_threshold <= 100.0:
            raise ConfigurationError("ai.uncertainty_threshold must be between 0 and 100")
        if not 1 <= self.max_suggestions <= 200:
            raise ConfigurationError("ai.max_suggestions must be between 1 and 200")
        if not self.ollama_url.startswith(("http://", "https://")):
            raise ConfigurationError("ai.ollama_url must start with http:// or https://")
        if not 1.0 <= self.ollama_timeout <= 600.0:
            raise ConfigurationError("ai.ollama_timeout must be between 1 and 600")


@dataclass(frozen=True)
class WebSettings:
    host: str = "127.0.0.1"
    port: int = 8000
    max_upload_mb: int = 25
    max_files: int = 12
    max_pixels: int = 40_000_000
    job_ttl_hours: int = 24
    secret_key: str = field(default_factory=lambda: os.urandom(24).hex())
    debug: bool = False
    # Hosted-instance controls. An access key turns the public URL into a
    # private tool; rate limiting keeps a shared deployment usable.
    access_key: str = ""
    rate_limit_per_minute: int = 20
    # Trust one reverse proxy (Cloudflare tunnel, nginx, Caddy) in front of the
    # app. Required for correct HTTPS URLs and per-IP rate limiting when hosted.
    trust_proxy: bool = False
    # Binding beyond localhost without an access key is refused unless this is
    # explicitly set. The CLI flag --allow-public sets it for a single run.
    allow_public_bind: bool = False
    # Absolute transport cap for a single upload request.
    max_request_mb: int = 256
    # Limits that apply when a valid Pro license is supplied.
    pro_max_upload_mb: int = 60
    pro_max_files: int = 40

    def __post_init__(self) -> None:
        if not 0 <= self.port <= 65535:
            raise ConfigurationError("web.port must be between 0 and 65535")
        if not 1 <= self.max_upload_mb <= 500:
            raise ConfigurationError("web.max_upload_mb must be between 1 and 500")
        if not 1 <= self.max_files <= 100:
            raise ConfigurationError("web.max_files must be between 1 and 100")
        if not 1_000_000 <= self.max_pixels <= 500_000_000:
            raise ConfigurationError("web.max_pixels must be between 1M and 500M")
        if not 1 <= self.job_ttl_hours <= 8760:
            raise ConfigurationError("web.job_ttl_hours must be between 1 and 8760")
        if not 0 <= self.rate_limit_per_minute <= 10_000:
            raise ConfigurationError("web.rate_limit_per_minute must be between 0 and 10000")
        if not 1 <= self.pro_max_upload_mb <= 500:
            raise ConfigurationError("web.pro_max_upload_mb must be between 1 and 500")
        if not 1 <= self.pro_max_files <= 200:
            raise ConfigurationError("web.pro_max_files must be between 1 and 200")
        if not 1 <= self.max_request_mb <= 2048:
            raise ConfigurationError("web.max_request_mb must be between 1 and 2048")
        if not isinstance(self.trust_proxy, bool):
            raise ConfigurationError("web.trust_proxy must be true or false")
        if not isinstance(self.allow_public_bind, bool):
            raise ConfigurationError("web.allow_public_bind must be true or false")


LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "::1", ""}


def is_local_host(host: str) -> bool:
    """True for loopback names; everything else needs a key or an override."""
    return (host or "").strip().lower() in LOCAL_HOSTNAMES


@dataclass(frozen=True)
class BillingSettings:
    """Optional monetisation settings.

    BlurX works fully without any of this: billing is only enabled when a
    Stripe secret key is configured. Licenses are self-contained signed tokens,
    so no database or paid service is required.
    """

    enabled: bool = False
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    currency: str = "usd"
    pro_amount_cents: int = 900
    pro_days: int = 365
    license_secret: str = ""
    support_url: str = "https://github.com/sponsors/Venu-exe"
    license_issuer: str = "BlurX"
    # Direct payments without Stripe, a company or a domain. A UPI ID (India)
    # turns the /pricing page into a working checkout: the buyer scans a QR,
    # pays, and you mint their license with `blurx license create --store`.
    upi_id: str = ""
    payee_name: str = ""
    price_inr: int = 499
    payment_link: str = ""
    contact_email: str = ""

    def __post_init__(self) -> None:
        if not 0 <= self.pro_amount_cents <= 10_000_000:
            raise ConfigurationError("billing.pro_amount_cents must be between 0 and 10000000")
        if not 1 <= self.pro_days <= 3650:
            raise ConfigurationError("billing.pro_days must be between 1 and 3650")
        if not 3 <= len(self.currency) <= 3 or not self.currency.isalpha():
            raise ConfigurationError("billing.currency must be a three-letter code, e.g. usd")
        if not self.support_url.startswith(("http://", "https://")):
            raise ConfigurationError("billing.support_url must start with http:// or https://")
        if self.upi_id and (
            "@" not in self.upi_id or len(self.upi_id) > 120 or " " in self.upi_id
        ):
            raise ConfigurationError(
                "billing.upi_id must look like 'name@bank' (no spaces)"
            )
        if not 0 <= self.price_inr <= 1_000_000:
            raise ConfigurationError("billing.price_inr must be between 0 and 1000000")
        if self.payment_link and not self.payment_link.startswith(("http://", "https://")):
            raise ConfigurationError(
                "billing.payment_link must start with http:// or https://"
            )


@dataclass(frozen=True)
class AppSettings:
    log_level: str = "INFO"
    data_dir: str = ""
    preprocessing: PreprocessSettings = field(default_factory=PreprocessSettings)
    ocr: OCRSettings = field(default_factory=OCRSettings)
    fusion: FusionSettings = field(default_factory=FusionSettings)
    code: CodeSettings = field(default_factory=CodeSettings)
    ai: AISettings = field(default_factory=AISettings)
    web: WebSettings = field(default_factory=WebSettings)
    billing: BillingSettings = field(default_factory=BillingSettings)

    def __post_init__(self) -> None:
        if self.log_level.upper() not in {
            "DEBUG",
            "INFO",
            "WARNING",
            "ERROR",
            "CRITICAL",
        }:
            raise ConfigurationError("log_level must be DEBUG, INFO, WARNING, ERROR or CRITICAL")

    def resolve_data_dir(self) -> Path:
        raw = self.data_dir or os.environ.get("BLURX_DATA_DIR") or str(Path.cwd() / ".blurx-data")
        return Path(raw).expanduser().resolve()

    def public_dict(self) -> dict[str, Any]:
        """Safe-to-expose subset used by the web API."""
        return {
            "version": _package_version(),
            "allowed_extensions": sorted(SUPPORTED_EXTENSIONS),
            "max_upload_mb": self.web.max_upload_mb,
            "max_files": self.web.max_files,
            "max_pixels": self.web.max_pixels,
            "pro_max_upload_mb": self.web.pro_max_upload_mb,
            "pro_max_files": self.web.pro_max_files,
            "requires_access_key": bool(self.web.access_key),
            "modes": ["auto", "code", "document"],
            "ai_providers": ["none", "heuristic", "ollama"],
            "default_ai_provider": self.ai.provider,
            "low_confidence": self.ocr.low_confidence,
            "languages": list(self.ocr.languages),
            "ocr_backends": list(self.ocr.backends),
            "billing_enabled": bool(self.billing.enabled and self.billing.stripe_secret_key),
            "payments": {
                "upi_id": self.billing.upi_id,
                "payee_name": self.billing.payee_name or self.billing.license_issuer,
                "price_inr": self.billing.price_inr,
                "payment_link": self.billing.payment_link,
                "contact_email": self.billing.contact_email,
                "stripe": bool(self.billing.enabled and self.billing.stripe_secret_key),
            },
            "support_url": self.billing.support_url,
            "disclaimer": DISCLAIMER,
        }


def _package_version() -> str:
    try:
        from importlib.metadata import version

        return version("blurx")
    except Exception:  # pragma: no cover - source checkout
        return "1.0.0"


DISCLAIMER = (
    "BlurX recovers only information that is still present in the image pixels. "
    "It cannot reveal text that was removed, covered by opaque redaction, or reduced "
    "below the information limit of the capture. AI suggestions are guesses, not "
    "recovered text, and are never merged into OCR output automatically."
)

SUPPORTED_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
}

_ENV_PREFIX = "BLURX"
_ROOT_FIELDS = {"log_level", "data_dir"}
_SECTIONS = {
    "preprocessing": PreprocessSettings,
    "ocr": OCRSettings,
    "fusion": FusionSettings,
    "code": CodeSettings,
    "ai": AISettings,
    "web": WebSettings,
    "billing": BillingSettings,
}


def _coerce(value: Any, hint: Any) -> Any:
    origin = get_origin(hint)
    if origin is tuple:
        args = get_args(hint)
        element = args[0] if args else str
        if isinstance(value, str):
            items = [part.strip() for part in value.split(",") if part.strip()]
        elif isinstance(value, (list, tuple, set)):
            items = list(value)
        else:
            raise ConfigurationError(f"expected a list for {hint}, got {value!r}")
        return tuple(_coerce(item, element) for item in items)
    if hint is bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in TRUE_VALUES:
            return True
        if text in FALSE_VALUES:
            return False
        raise ConfigurationError(f"expected a boolean, got {value!r}")
    if hint is int:
        if isinstance(value, bool):
            raise ConfigurationError(f"expected an integer, got {value!r}")
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(f"expected an integer, got {value!r}") from exc
    if hint is float:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(f"expected a number, got {value!r}") from exc
    if hint is str:
        return str(value)
    return value


def _build_section(section: str, cls: type, data: dict[str, Any]) -> Any:
    if not isinstance(data, dict):
        raise ConfigurationError(f"[{section}] must be a TOML table")
    hints = get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    for key, value in data.items():
        if key not in hints:
            raise ConfigurationError(
                f"unknown option '{key}' in [{section}]. "
                f"Valid options: {', '.join(sorted(hints))}"
            )
        kwargs[key] = _coerce(value, hints[key])
    try:
        return cls(**kwargs)
    except TypeError as exc:
        raise ConfigurationError(f"invalid [{section}] configuration: {exc}") from exc


def _candidate_paths(explicit: str | Path | None) -> list[Path]:
    if explicit:
        return [Path(explicit).expanduser()]
    env_path = os.environ.get("BLURX_CONFIG")
    if env_path:
        return [Path(env_path).expanduser()]
    return [
        Path.cwd() / CONFIG_FILENAME,
        Path.cwd() / "config" / CONFIG_FILENAME,
        Path.home() / ".config" / "blurx" / CONFIG_FILENAME,
    ]


def _apply_file(settings: AppSettings, path: Path) -> AppSettings:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigurationError(f"cannot read configuration file {path}: {exc}") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigurationError(f"invalid TOML in {path}: {exc}") from exc

    updates: dict[str, Any] = {}
    for key, value in data.items():
        if key in _SECTIONS:
            updates[key] = _build_section(key, _SECTIONS[key], value)
        elif key in _ROOT_FIELDS:
            updates[key] = _coerce(value, type(getattr(settings, key)))
        else:
            raise ConfigurationError(
                f"unknown top-level option '{key}' in {path}. "
                f"Valid sections: {', '.join(sorted(_SECTIONS))}; "
                f"valid root options: {', '.join(sorted(_ROOT_FIELDS))}"
            )
    return replace(settings, **updates)


def _apply_env(settings: AppSettings) -> AppSettings:
    updates: dict[str, Any] = {}
    for root_field in fields(settings):
        value = getattr(settings, root_field.name)
        if not is_dataclass(value):
            env_name = f"{_ENV_PREFIX}_{root_field.name.upper()}"
            if env_name in os.environ:
                updates[root_field.name] = _coerce(
                    os.environ[env_name], type(value)
                )
            continue
        hints = get_type_hints(type(value))
        section_updates: dict[str, Any] = {}
        for section_field in fields(value):
            env_name = (
                f"{_ENV_PREFIX}_{root_field.name.upper()}_{section_field.name.upper()}"
            )
            if env_name in os.environ:
                section_updates[section_field.name] = _coerce(
                    os.environ[env_name], hints[section_field.name]
                )
        if root_field.name == "web" and "BLURX_WEB_PORT" not in os.environ:
            # Render, Fly, Railway, Heroku and Cloud Run all inject PORT.
            platform_port = os.environ.get("PORT", "").strip()
            if platform_port.isdigit():
                section_updates.setdefault("port", int(platform_port))
        if section_updates:
            try:
                updates[root_field.name] = replace(cast(Any, value), **section_updates)
            except ConfigurationError:
                raise
            except Exception as exc:
                raise ConfigurationError(
                    f"invalid environment configuration for [{root_field.name}]: {exc}"
                ) from exc
    return replace(settings, **updates)


def load_settings(config_path: str | Path | None = None) -> AppSettings:
    """Load and validate settings from defaults, TOML and environment."""
    settings = AppSettings()
    path = next((candidate for candidate in _candidate_paths(config_path) if candidate.is_file()), None)
    if path is not None:
        settings = _apply_file(settings, path)
    elif config_path is not None:
        raise ConfigurationError(f"configuration file not found: {config_path}")
    return _apply_env(settings)


def find_config_path(config_path: str | Path | None = None) -> Path | None:
    return next((candidate for candidate in _candidate_paths(config_path) if candidate.is_file()), None)
