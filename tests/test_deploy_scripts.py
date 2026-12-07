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
