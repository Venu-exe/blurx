"""Sanity checks for the deployment scripts and unit templates.

The hosting scripts cannot be executed in CI (they install packages and need
root), but a broken shell script or a unit that lost its placeholders is a
silent failure that only shows up on the server. These tests catch both.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"

SCRIPTS = sorted(DEPLOY.glob("*.sh"))
UNITS = sorted(DEPLOY.glob("*.service"))


def test_the_deploy_directory_is_discoverable():
    assert SCRIPTS, "no deployment scripts found"
    assert UNITS, "no systemd units found"


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_parse(script):
    result = subprocess.run(
        ["bash", "-n", str(script)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_start_with_a_shebang_and_fail_fast(script):
    lines = script.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("#!")
    # The directive comes after the header comment block, but must be present.
    assert any(line.strip() == "set -euo pipefail" for line in lines)


@pytest.mark.parametrize("unit", UNITS, ids=lambda p: p.name)
def test_units_have_the_required_sections(unit):
    body = unit.read_text(encoding="utf-8")

    for section in ("[Unit]", "[Service]", "[Install]"):
        assert section in body, f"{unit.name} is missing {section}"
    assert "ExecStart=" in body


def test_vm_unit_hides_its_placeholders_from_installers():
    body = (DEPLOY / "blurx-system.service").read_text(encoding="utf-8")

    # provision-vm.sh substitutes these; a literal one would break the host.
    for placeholder in ("__APP_DIR__", "__DATA_DIR__", "__SERVICE_USER__"):
        assert placeholder in body
    assert "ReadWritePaths=__DATA_DIR__" in body
    assert "ProtectSystem=strict" in body


def test_provisioner_substitutes_every_placeholder():
    body = (DEPLOY / "provision-vm.sh").read_text(encoding="utf-8")

    assert "blurx-system.service" in body
    for placeholder in ("__APP_DIR__", "__DATA_DIR__", "__SERVICE_USER__"):
        assert placeholder in body, f"the provisioner never fills in {placeholder}"
    # It must not silently overwrite a configured deployment.
    assert "keeping the existing" in body


def test_duckdns_updater_never_echoes_the_token():
    body = (DEPLOY / "duckdns-update.sh").read_text(encoding="utf-8")

    assert "DUCKDNS_TOKEN" in body
    assert 'echo "duckdns: request failed: $OUT"' in body
    # The token must not appear in any success or failure message.
    for line in body.splitlines():
        if line.strip().startswith(("echo", "printf")):
            assert "$TOKEN" not in line or "missing" in line


def _fake_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".config" / "blurx").mkdir(parents=True)
    (home / ".config" / "blurx" / "duckdns.env").write_text(
        "DUCKDNS_DOMAIN=blurx\nDUCKDNS_TOKEN=super-secret-token\n", encoding="utf-8"
    )
    (home / ".config" / "blurx" / "blurx.env").write_text(
        'BLURX_BILLING_UPI_ID="seller@okhdfcbank"\n'
        'BLURX_BILLING_PRICE_INR=499\n'
        'BLURX_BILLING_PAYEE_NAME="Venu Gopal"\n',
        encoding="utf-8",
    )
    return home


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
def test_cutover_dry_run_plans_without_connecting(tmp_path):
    home = _fake_home(tmp_path)

    result = subprocess.run(
        [str(DEPLOY / "cutover-to-vm.sh"), "ubuntu@203.0.113.9", "--dry-run"],
        capture_output=True,
        text=True,
        env={"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
    )

    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "https://blurx.duckdns.org" in out
    assert "dry run" in out
    # The token must never be printed, in dry run or otherwise.
    assert "super-secret-token" not in out + result.stderr
    assert "***redacted***" in out
    assert "seller@okhdfcbank" in out


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
def test_cutover_refuses_a_host_without_a_user(tmp_path):
    result = subprocess.run(
        [str(DEPLOY / "cutover-to-vm.sh"), "203.0.113.9", "--dry-run"],
        capture_output=True,
        text=True,
        env={"HOME": str(_fake_home(tmp_path)), "PATH": "/usr/bin:/bin"},
    )

    assert result.returncode != 0
    assert "user@host" in result.stderr


def test_render_blueprint_is_valid_and_has_no_paid_only_features():
    yaml = pytest.importorskip("yaml")

    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    service = blueprint["services"][0]
    keys = {item["key"] for item in service["envVars"]}

    assert service["plan"] == "free"
    assert service["runtime"] == "docker"
    assert service["healthCheckPath"] == "/healthz"
    # Free instances have no persistent disk; asking for one fails the deploy.
    assert "disk" not in service
    # The license secret must survive redeploys, so it is a stable env var.
    assert "BLURX_BILLING_LICENSE_SECRET" in keys
    assert service["envVars"][[k["key"] for k in service["envVars"]].index(
        "BLURX_BILLING_LICENSE_SECRET"
    )]["generateValue"] is True
