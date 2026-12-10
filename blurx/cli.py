"""Command line interface for BlurX."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import __version__
from .config import AppSettings, find_config_path, is_local_host, load_settings
from .errors import BlurXError, ConfigurationError
from .io_utils import SUPPORTED_EXTENSIONS
from .logging_setup import configure_logging, get_logger
from .ocr import backend_statuses
from .ocr.tesseract_engine import installation_report
from .pipeline import BlurXPipeline
from .reconstruction import provider_statuses
from .reporting import write_artifacts

logger = get_logger("cli")

BANNER = r"""
 ____  _    _   _ ____  __  __
| __ )| |  | | | |  _ \ \ \/ /
|  _ \| |  | | | | |_) | \  /
| |_) | |__| |_| |  _ <  /  \
|____/|_____\___/|_| \_\/_/\_\
Image text & code restoration — with honest provenance
"""


def _collect_files(inputs: list[str], recursive: bool) -> list[Path]:
    files: list[Path] = []
    for raw in inputs:
        path = Path(raw).expanduser()
        if not path.exists():
            raise ConfigurationError(f"Input does not exist: {path}")
        if path.is_dir():
            pattern = "**/*" if recursive else "*"
            for candidate in sorted(path.glob(pattern)):
                if candidate.is_file() and candidate.suffix.lower() in SUPPORTED_EXTENSIONS:
                    files.append(candidate)
        elif path.is_file():
            files.append(path)
        else:
            raise ConfigurationError(f"Unsupported input: {path}")
    seen: set[Path] = set()
    unique: list[Path] = []
    for item in files:
        resolved = item.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(item)
    if not unique:
        raise ConfigurationError("No supported image files were found.")
    return unique


def _unique_directory(base: Path, name: str) -> Path:
    candidate = base / name
    index = 2
    while candidate.exists():
        candidate = base / f"{name}-{index}"
        index += 1
    return candidate


def _status_symbol(result) -> str:
    critical = any(item["severity"] == "critical" for item in result.warnings)
    if critical:
        return "!"
    if result.ocr["confidence"] < 60:
        return "~"
    return "+"


def _print_summary(result, artifact_dir: Path | None) -> None:
    data = result.to_dict()
    confidence = data["ocr"]["confidence"]
    language = data["code"]["language"]
    location = f" -> {artifact_dir}" if artifact_dir else ""
    print(
        f"{_status_symbol(result)} {result.filename}: "
        f"conf {confidence:.0f}% | {language} | "
        f"{data['ocr']['line_count']} line(s) | "
        f"{len(data['warnings'])} warning(s){location}"
    )
    for warning in data["warnings"]:
        if warning["severity"] in {"critical", "warning"}:
            print(f"    {warning['severity'].upper()}: {warning['message']}")


def cmd_analyze(args, settings: AppSettings) -> int:
    try:
        files = _collect_files(args.inputs, args.recursive)
    except BlurXError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 2
    if args.max_files and len(files) > args.max_files:
        print(
            f"error: {len(files)} files found, above --max-files {args.max_files}",
            file=sys.stderr,
        )
        return 2

    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    languages = None
    if args.languages:
        languages = tuple(item.strip() for item in args.languages.split(",") if item.strip())
    if args.ocr_backends:
        backends = tuple(
            item.strip().lower() for item in args.ocr_backends.split(",") if item.strip()
        )
        settings = replace(settings, ocr=replace(settings.ocr, backends=backends))

    pipeline = BlurXPipeline(settings)
    results = []
    failures: list[tuple[Path, str]] = []

    def process(path: Path):
        started = time.perf_counter()
        result = pipeline.analyze_file(
            path,
            mode=args.mode,
            ai_provider=args.ai,
            languages=languages,
        )
        elapsed = time.perf_counter() - started
        return path, result, elapsed

    if args.workers > 1 and len(files) > 1:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(process, path): path for path in files}
            ordered = []
            for path in files:
                future = next(f for f, p in futures.items() if p == path)
                try:
                    ordered.append(future.result())
                except BlurXError as exc:
                    failures.append((path, exc.message))
        outcomes = ordered
    else:
        outcomes = []
        for path in files:
            try:
                outcomes.append(process(path))
            except BlurXError as exc:
                failures.append((path, exc.message))
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception("Unexpected failure for %s", path)
                failures.append((path, str(exc)))

    for path, result, elapsed in outcomes:
        target = None
        if not args.no_artifacts:
            target = (
                out_dir
                if len(files) == 1
                else _unique_directory(out_dir, path.stem)
            )
            try:
                write_artifacts(result, target)
            except OSError as exc:
                failures.append((path, f"could not write artifacts: {exc}"))
                target = None
        results.append(result)
        if not args.json:
            _print_summary(result, target)
            print(f"    analysis time {elapsed:.1f}s")
        else:
            logger.debug("Analysed %s in %.1fs", path, elapsed)

    if args.json:
        payload = [item.to_dict() for item in results]
        print(json.dumps(payload[0] if len(payload) == 1 else payload, ensure_ascii=False, indent=2))

    if failures:
        if not args.json:
            print("\nFailures:", file=sys.stderr)
        for path, message in failures:
            print(f"  {path}: {message}", file=sys.stderr)
        return 1 if results else 2
    if not args.json:
        total = sum(item.timings_ms.get("total", 0) for item in results) / 1000
        print(f"\nDone: {len(results)} image(s) in {total:.1f}s")
    return 0


def cmd_serve(args, settings: AppSettings) -> int:
    from .web.app import create_app

    web_settings = replace(
        settings.web,
        host=args.host or settings.web.host,
        port=args.port if args.port is not None else settings.web.port,
        debug=args.debug,
        allow_public_bind=bool(args.allow_public or settings.web.allow_public_bind),
    )
    if not is_local_host(web_settings.host):
        if web_settings.debug:
            print(
                "error: --debug is only allowed on a localhost bind; the Werkzeug "
                "debugger must never be exposed to a network.",
                file=sys.stderr,
            )
            return 2
        if not web_settings.access_key and not web_settings.allow_public_bind:
            print(
                f"error: refusing to bind {web_settings.host} without an access key.",
                file=sys.stderr,
            )
            print(
                "Set BLURX_WEB_ACCESS_KEY (recommended) or pass --allow-public to "
                "override explicitly.",
                file=sys.stderr,
            )
            return 2
    runtime = replace(settings, web=web_settings)
    app = create_app(runtime)
    url_host = "127.0.0.1" if web_settings.host in {"0.0.0.0", "::"} else web_settings.host
    url = f"http://{url_host}:{web_settings.port}"
    print(BANNER)
    print(f"BlurX {__version__} — {url}")
    print(f"Data directory: {runtime.resolve_data_dir()}")
    if not is_local_host(web_settings.host):
        if web_settings.access_key:
            print("WARNING: bound beyond localhost; an access key is required.")
        else:
            print(
                "WARNING: bound beyond localhost without authentication because "
                "--allow-public/BLURX_WEB_ALLOW_PUBLIC_BIND was set."
            )
    if args.open:
        import webbrowser

        webbrowser.open(url)
    app.run(
        host=web_settings.host,
        port=web_settings.port,
        debug=web_settings.debug,
        threaded=True,
        use_reloader=False,
    )
    return 0


def cmd_license(args, settings: AppSettings) -> int:
    """Create and verify Pro licenses without needing a payment provider."""
    from .billing import mint_license, store_license, verify_license

    if args.license_command == "create":
        try:
            key = mint_license(settings, email=args.email, days=args.days)
            if args.store:
                store_license(settings, key, args.email)
        except BlurXError as exc:
            print(f"error: {exc.message}", file=sys.stderr)
            return 2
        if args.output:
            Path(args.output).write_text(key + "\n", encoding="utf-8")
            print(f"License written to {args.output}")
        else:
            print(key)
        if args.store:
            print(
                "Stored for self-service claim: the buyer can fetch it on /pricing "
                "with this email.",
                file=sys.stderr,
            )
        print(
            "Send this key to the customer. They enter it in the web UI "
            "(or send it as the X-BlurX-License header).",
            file=sys.stderr,
        )
        return 0

    if args.license_command == "verify":
        license_info = verify_license(settings, args.key)
        if not license_info:
            print("invalid", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(license_info.to_dict(), indent=2))
        else:
            print(
                f"valid | {license_info.plan} | {license_info.email} | "
                f"{license_info.days_left} day(s) left"
            )
        return 0

    if args.license_command == "list":
        licenses_dir = settings.resolve_data_dir() / "licenses"
        records = []
        for candidate in sorted(licenses_dir.glob("*.json")) if licenses_dir.is_dir() else []:
            try:
                records.append(json.loads(candidate.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        if args.json:
            print(json.dumps(records, indent=2))
        else:
            for record in records:
                print(f"{record.get('email', '?')}: {record.get('license', '')}")
        return 0

    print("unknown license command", file=sys.stderr)
    return 2


def cmd_doctor(args, settings: AppSettings) -> int:
    report = installation_report(settings.ocr.tesseract_cmd or None)
    data_dir = settings.resolve_data_dir()
    writable = True
    write_error = ""
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        writable = False
        write_error = str(exc)

    payload: dict[str, Any] = {
        "blurx": __version__,
        "python": sys.version.split()[0],
        "config_file": str(find_config_path(args.config) or ""),
        "data_dir": str(data_dir),
        "data_dir_writable": writable,
        "tesseract": report,
        "ocr_backends": backend_statuses(settings.ocr),
        "configured_languages": list(settings.ocr.languages),
        "providers": provider_statuses(settings.ai),
        "opencv": _module_version("cv2"),
        "numpy": _module_version("numpy"),
        "pillow": _module_version("PIL"),
    }
    healthy = writable and all(item["available"] for item in payload["ocr_backends"])
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0 if healthy else 1

    print(BANNER)
    print(f"BlurX      {__version__}")
    print(f"Python     {payload['python']}")
    print(f"OpenCV     {payload['opencv']}")
    print(f"NumPy      {payload['numpy']}")
    print(f"Pillow     {payload['pillow']}")
    print(f"Config     {payload['config_file'] or '(defaults)'}")
    print(f"Data dir   {data_dir} ({'writable' if writable else 'NOT writable: ' + write_error})")
    if report["available"]:
        print(f"Tesseract  {report['version']} at {shutil.which(str(report['binary'])) or report['binary']}")
        print(f"Languages  {', '.join(report['languages'])}")
        missing = [
            language
            for language in settings.ocr.languages
            if report["languages"] and language not in report["languages"]
        ]
        if missing:
            print(f"WARNING: configured languages missing: {', '.join(missing)}")
    else:
        print(f"Tesseract  UNAVAILABLE — {report['error']}")
        print("           Install Tesseract or set BLURX_OCR_TESSERACT_CMD.")
    print("Providers")
    for provider in payload["providers"]:
        mark = "ok" if provider["available"] else "unavailable"
        print(f"  {provider['name']:<10} {mark:<12} {provider['detail']}")
    print("OCR backends")
    for backend in payload["ocr_backends"]:
        mark = "ok" if backend["available"] else "unavailable"
        version = f" {backend['version']}" if backend.get("version") else ""
        print(f"  {backend['name']:<10} {mark:<12}{version} {backend['detail']}")
    print()
    print("Status: " + ("ready" if healthy else "needs attention"))
    return 0 if healthy else 1


def _module_version(name: str) -> str:
    try:
        module = __import__(name)
        return getattr(module, "__version__", "?")
    except Exception:  # pragma: no cover
        return "missing"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blurx",
        description="Recover readable text/code from images with honest provenance.",
    )
    parser.add_argument("--version", action="version", version=f"BlurX {__version__}")
    parser.add_argument("--config", help="Path to a blurx.toml configuration file")
    parser.add_argument("--log-level", help="Override log level (DEBUG, INFO, ...)")
    parser.add_argument("--log-file", help="Write logs to a rotating file")

    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze = subparsers.add_parser("analyze", help="Analyse one or more images")
    analyze.add_argument("inputs", nargs="+", help="Image files or directories")
    analyze.add_argument("-o", "--out", default="blurx-output", help="Output directory")
    analyze.add_argument(
        "--mode", choices=["auto", "code", "document"], default="auto",
        help="Indentation strategy (default: auto)",
    )
    analyze.add_argument(
        "--ai", choices=["none", "heuristic", "ollama"], default=None,
        help="Contextual suggestion provider (default: config, usually none)",
    )
    analyze.add_argument("--languages", help="Tesseract languages, e.g. eng,deu")
    analyze.add_argument(
        "--ocr-backends",
        help=(
            "Comma-separated OCR backends in preference order (default: tesseract). "
            "PaddleOCR requires the optional extra: pip install 'blurx[paddle]'."
        ),
    )
    analyze.add_argument("-r", "--recursive", action="store_true", help="Recurse into directories")
    analyze.add_argument(
        "--no-artifacts", action="store_true", help="Do not write text/code/report files"
    )
    analyze.add_argument("--json", action="store_true", help="Print the JSON report to stdout")
    analyze.add_argument("--workers", type=int, default=1, help="Parallel images (default 1)")
    analyze.add_argument("--max-files", type=int, default=0, help="Refuse more than N files")

    serve = subparsers.add_parser("serve", help="Start the local web interface")
    serve.add_argument("--host", default=None, help="Bind host (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=None, help="Bind port (default 8000)")
    serve.add_argument("--debug", action="store_true", help="Flask debug mode (local only)")
    serve.add_argument(
        "--allow-public",
        action="store_true",
        help="Allow a non-localhost bind without an access key (not recommended)",
    )
    serve.add_argument("--open", action="store_true", help="Open a browser window")

    doctor = subparsers.add_parser("doctor", help="Check the local installation")
    doctor.add_argument("--json", action="store_true", help="Machine-readable output")

    license_parser = subparsers.add_parser(
        "license", help="Create and verify Pro licenses"
    )
    license_sub = license_parser.add_subparsers(dest="license_command", required=True)
    create = license_sub.add_parser("create", help="Mint a Pro license key")
    create.add_argument("--email", required=True, help="Customer email address")
    create.add_argument("--days", type=int, default=None, help="Validity in days")
    create.add_argument("--output", help="Write the key to a file instead of stdout")
    create.add_argument(
        "--store",
        action="store_true",
        help="Store the key so the buyer can claim it on /pricing by email",
    )
    verify = license_sub.add_parser("verify", help="Check whether a key is valid")
    verify.add_argument("key")
    verify.add_argument("--json", action="store_true", help="Machine-readable output")
    listing = license_sub.add_parser("list", help="List licenses issued by Stripe")
    listing.add_argument("--json", action="store_true", help="Machine-readable output")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.config)
    except ConfigurationError as exc:
        print(f"configuration error: {exc.message}", file=sys.stderr)
        return 2
    level = (args.log_level or settings.log_level).upper()
    configure_logging(level, log_file=args.log_file)

    try:
        if args.command == "analyze":
            return cmd_analyze(args, settings)
        if args.command == "serve":
            return cmd_serve(args, settings)
        if args.command == "doctor":
            return cmd_doctor(args, settings)
        if args.command == "license":
            return cmd_license(args, settings)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except BlurXError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"hint: {exc.hint}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
