"""Configuration loading, validation and precedence."""

from __future__ import annotations

from pathlib import Path

import pytest

from blurx.config import (
    AppSettings,
    AISettings,
    BillingSettings,
    CodeSettings,
    OCRSettings,
    PreprocessSettings,
    WebSettings,
    find_config_path,
    load_settings,
)
from blurx.errors import ConfigurationError


def test_defaults_are_valid_and_public_dict_is_safe():
    settings = AppSettings()
    public = settings.public_dict()

    assert settings.ocr.languages == ("eng",)
    assert settings.ai.provider == "none"
    assert public["default_ai_provider"] == "none"
    assert ".png" in public["allowed_extensions"]
    assert "secret_key" not in public
    assert public["modes"] == ["auto", "code", "document"]


@pytest.mark.parametrize(
    "factory",
    [
        lambda: PreprocessSettings(upscale_factor=0.4),
        lambda: PreprocessSettings(max_variants=2),
        lambda: PreprocessSettings(deblur="magic"),
        lambda: PreprocessSettings(adaptive_block=10),
        lambda: OCRSettings(languages=()),
        lambda: OCRSettings(psm_modes=(14,)),
        lambda: CodeSettings(indent_width=0),
        lambda: CodeSettings(indent_unit="tabs-and-spaces"),
        lambda: AISettings(provider="cloud"),
        lambda: AISettings(ollama_url="ftp://example"),
        lambda: WebSettings(max_upload_mb=0),
        lambda: WebSettings(max_pixels=10),
        lambda: WebSettings(job_ttl_hours=0),
        lambda: AppSettings(log_level="LOUD"),
    ],
)
def test_invalid_values_raise_configuration_error(factory):
    with pytest.raises(ConfigurationError):
        factory()


def test_toml_file_overrides_defaults(tmp_path: Path):
    config = tmp_path / "blurx.toml"
    config.write_text(
        """
log_level = "debug"
data_dir = "/tmp/blurx-data"

[preprocessing]
max_variants = 5
deblur = "wiener"

[ocr]
languages = ["eng", "deu"]
psm_modes = [6]

[ai]
provider = "heuristic"
uncertainty_threshold = 72.5
""",
        encoding="utf-8",
    )

    settings = load_settings(config)

    assert settings.log_level == "debug"
    assert settings.preprocessing.max_variants == 5
    assert settings.preprocessing.deblur == "wiener"
    assert settings.ocr.languages == ("eng", "deu")
    assert settings.ocr.psm_modes == (6,)
    assert settings.ai.provider == "heuristic"
    assert settings.ai.uncertainty_threshold == pytest.approx(72.5)


def test_unknown_toml_options_are_rejected(tmp_path: Path):
    config = tmp_path / "blurx.toml"
    config.write_text("[ocr]\nmagic = true\n", encoding="utf-8")

    with pytest.raises(ConfigurationError) as excinfo:
        load_settings(config)
    assert "unknown option 'magic'" in excinfo.value.message


def test_unknown_top_level_section_is_rejected(tmp_path: Path):
    config = tmp_path / "blurx.toml"
    config.write_text("[magic]\nvalue = 1\n", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        load_settings(config)


def test_invalid_toml_is_rejected(tmp_path: Path):
    config = tmp_path / "blurx.toml"
    config.write_text("[ocr\nlanguages = 1", encoding="utf-8")

    with pytest.raises(ConfigurationError) as excinfo:
        load_settings(config)
    assert "invalid TOML" in excinfo.value.message


def test_missing_explicit_config_is_reported(tmp_path: Path):
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings(tmp_path / "missing.toml")
    assert "not found" in excinfo.value.message


def test_environment_overrides_toml(tmp_path: Path, monkeypatch):
    config = tmp_path / "blurx.toml"
    config.write_text("[ocr]\nlanguages = ['eng']\n", encoding="utf-8")
    monkeypatch.setenv("BLURX_OCR_LANGUAGES", "eng,deu")
    monkeypatch.setenv("BLURX_AI_PROVIDER", "heuristic")
    monkeypatch.setenv("BLURX_PREPROCESSING_DENOISE", "false")

    settings = load_settings(config)

    assert settings.ocr.languages == ("eng", "deu")
    assert settings.ai.provider == "heuristic"
    assert settings.preprocessing.denoise is False


def test_bad_environment_value_raises(monkeypatch):
    monkeypatch.setenv("BLURX_OCR_TIMEOUT_SECONDS", "not-a-number")

    with pytest.raises(ConfigurationError):
        load_settings()


def test_find_config_path_returns_none_when_absent(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BLURX_CONFIG", raising=False)
    # Avoid picking up a config from the user's real home directory.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    assert find_config_path() is None


def test_public_dict_exposes_payment_options_without_secrets():
    settings = AppSettings(
        billing=BillingSettings(
            upi_id="seller@okhdfcbank",
            payee_name="Seller",
            price_inr=199,
            contact_email="seller@example.com",
        )
    )
    public = settings.public_dict()

    payments = public["payments"]
    assert payments["upi_id"] == "seller@okhdfcbank"
    assert payments["price_inr"] == 199
    assert payments["contact_email"] == "seller@example.com"
    assert "stripe_secret_key" not in public
    assert "license_secret" not in public


@pytest.mark.parametrize(
    "factory",
    [
        lambda: BillingSettings(upi_id="not-a-upi-id"),
        lambda: BillingSettings(upi_id="has space@bank"),
        lambda: BillingSettings(price_inr=-1),
        lambda: BillingSettings(payment_link="ftp://example.com/pay"),
        lambda: WebSettings(trust_proxy="yes"),
    ],
)
def test_invalid_billing_and_proxy_settings_are_rejected(factory):
    with pytest.raises(ConfigurationError):
        factory()
