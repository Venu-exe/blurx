"""Command line interface behaviour."""

from __future__ import annotations

import json
from pathlib import Path

from blurx.cli import build_parser, cmd_serve, main
from blurx.config import AppSettings, WebSettings


def test_parser_exposes_all_commands():
    parser = build_parser()

    analyze = parser.parse_args(["analyze", "image.png"])
    assert analyze.command == "analyze"
    assert analyze.out == "blurx-output"
    assert analyze.mode == "auto"

    serve = parser.parse_args(["serve", "--port", "9000"])
    assert serve.command == "serve"
    assert serve.port == 9000
    assert serve.allow_public is False

    doctor = parser.parse_args(["doctor", "--json"])
    assert doctor.command == "doctor"
    assert doctor.json is True


def test_serve_refuses_public_bind_without_key(capsys):
    parser = build_parser()
    args = parser.parse_args(["serve", "--host", "0.0.0.0"])
    settings = AppSettings(log_level="ERROR", web=WebSettings(host="127.0.0.1"))

    assert cmd_serve(args, settings) == 2
    captured = capsys.readouterr()
    assert "refusing to bind" in captured.err
    assert "--allow-public" in captured.err


def test_serve_refuses_public_debug_bind(capsys):
    parser = build_parser()
    args = parser.parse_args(["serve", "--host", "0.0.0.0", "--debug"])
    settings = AppSettings(log_level="ERROR", web=WebSettings(host="127.0.0.1"))

    assert cmd_serve(args, settings) == 2
    assert "debug" in capsys.readouterr().err.lower()


def test_doctor_json_reports_installation(
    monkeypatch, tmp_path: Path, capsys, require_tesseract
):
    monkeypatch.setenv("BLURX_DATA_DIR", str(tmp_path / "data"))

    code = main(["doctor", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["tesseract"]["available"] is True
    assert payload["data_dir_writable"] is True
    assert {item["name"] for item in payload["providers"]} == {
        "none",
        "heuristic",
        "ollama",
    }


def test_doctor_reports_missing_tesseract(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setenv("BLURX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(
        "BLURX_OCR_TESSERACT_CMD", str(tmp_path / "definitely-not-tesseract")
    )

    code = main(["doctor", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 1
    assert payload["tesseract"]["available"] is False
    assert "not found" in payload["tesseract"]["error"].lower()


def test_analyze_json_end_to_end(
    monkeypatch, tmp_path: Path, capsys, clean_code_png, require_tesseract
):
    monkeypatch.setenv("BLURX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BLURX_OCR_PSM_MODES", "6")
    monkeypatch.setenv("BLURX_PREPROCESSING_MAX_VARIANTS", "3")

    image = tmp_path / "snippet.png"
    image.write_bytes(clean_code_png)

    code = main(["analyze", str(image), "--json", "--no-artifacts"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["ocr"]["source"] == "ocr"
    assert "calculate_total" in payload["ocr"]["text"]
    assert payload["code"]["source"] == "ocr+layout_geometry"


def test_analyze_missing_input_returns_error(tmp_path: Path, capsys):
    code = main(["analyze", str(tmp_path / "missing.png")])

    assert code == 2
    assert "does not exist" in capsys.readouterr().err.lower()


def test_license_create_and_verify(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setenv("BLURX_DATA_DIR", str(tmp_path / "data"))

    assert main(["license", "create", "--email", "buyer@example.com", "--days", "30"]) == 0
    key = capsys.readouterr().out.strip()

    assert key.startswith("BLRX1.")
    assert main(["license", "verify", key]) == 0
    assert "valid" in capsys.readouterr().out

    assert main(["license", "verify", "BLRX1.bogus.bogus"]) == 1
    capsys.readouterr()


def test_license_create_rejects_bad_email(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setenv("BLURX_DATA_DIR", str(tmp_path / "data"))

    assert main(["license", "create", "--email", "nope"]) == 2
    assert "email" in capsys.readouterr().err.lower()


def test_license_create_store_enables_self_service_claim(monkeypatch, tmp_path, capsys):
    from blurx.billing import claim_license
    from blurx.config import load_settings

    monkeypatch.setenv("BLURX_DATA_DIR", str(tmp_path / "data"))
    assert main(
        ["license", "create", "--email", "buyer@example.com", "--days", "30", "--store"]
    ) == 0
    key = capsys.readouterr().out.strip().splitlines()[0]

    assert claim_license(load_settings(), "buyer@example.com") == key
    assert claim_license(load_settings(), "other@example.com") is None
