"""Capture README media for BlurX.

Produces:
  * docs/media/*.png   – screenshots ("photos") of the real web UI
  * /tmp/opencode/frames/*.png – video frames (UI + rendered terminal)

Everything is captured from the running application; nothing is mocked or
AI-generated, so the README shows exactly what users get.

Usage:
    BLURX_MEDIA_URL=http://127.0.0.1:8232 .venv/bin/python scripts/capture_media.py
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs" / "media"
FRAMES = Path(os.environ.get("BLURX_FRAMES", "/tmp/opencode/frames"))
BASE_URL = os.environ.get("BLURX_MEDIA_URL", "http://127.0.0.1:8232")

MONO = "/usr/share/fonts/TTF/DejaVuSansMono.ttf"
SANS = "/usr/share/fonts/TTF/DejaVuSans.ttf"
SANS_BOLD = "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"

WIDTH, HEIGHT = 1440, 900


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def save_screenshot(driver, name: str) -> Path:
    MEDIA.mkdir(parents=True, exist_ok=True)
    target = MEDIA / name
    driver.save_screenshot(str(target))
    print(f"  photo: docs/media/{name}")
    return target


def frame(driver, index: int, hold: float = 0.0) -> Path:
    """Save the current viewport as a video frame."""
    FRAMES.mkdir(parents=True, exist_ok=True)
    target = FRAMES / f"ui_{index:04d}.png"
    driver.save_screenshot(str(target))
    if hold:
        time.sleep(hold)
    return target


def scroll_to(driver, y: int) -> None:
    driver.execute_script(f"window.scrollTo(0, {y});")


def js_click(driver, element) -> None:
    """Click through JavaScript so sticky headers cannot intercept the click."""
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
    time.sleep(0.2)
    driver.execute_script("arguments[0].click();", element)


def click_sample(driver, wait, label: str) -> None:
    """Click a sample chip reliably (it may be outside the viewport)."""
    element = wait.until(
        EC.presence_of_element_located(
            (By.XPATH, f"//button[contains(@class,'sample-chip')][contains(.,'{label}')]")
        )
    )
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
    time.sleep(0.3)
    driver.execute_script("arguments[0].click();", element)


def terminal_frame(lines: list[str], index: int, title: str = "") -> Path:
    """Render captured terminal output into a video frame."""
    FRAMES.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (WIDTH, HEIGHT), (9, 13, 19))
    draw = ImageDraw.Draw(image)
    mono = font(MONO, 21)
    small = font(MONO, 16)
    y = 70
    if title:
        draw.text((70, 38), title, font=font(SANS_BOLD, 26), fill=(94, 234, 212))
        y = 100
    for line in lines:
        color = (232, 238, 245)
        stripped = line.strip()
        if stripped.startswith("$"):
            color = (94, 234, 212)
        elif stripped.startswith("!"):
            color = (251, 113, 133)
        elif stripped.startswith("~"):
            color = (251, 191, 36)
        elif stripped.startswith("+"):
            color = (52, 211, 153)
        elif stripped.startswith("CRITICAL") or "CRITICAL:" in stripped:
            color = (251, 113, 133)
        elif stripped.startswith("WARNING"):
            color = (251, 191, 36)
        draw.text((70, y), line, font=mono, fill=color)
        y += 32
        if y > HEIGHT - 60:
            break
    target = FRAMES / f"term_{index:04d}.png"
    image.save(target)
    return target


def run_command(command: list[str], cwd: Path = ROOT) -> list[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        env={**os.environ, "BLURX_LOG_LEVEL": "ERROR"},
    )
    output = (result.stdout or "") + (result.stderr or "")
    return output.rstrip().splitlines()


def main() -> int:
    if shutil.which("google-chrome") is None:
        print("google-chrome is required", file=sys.stderr)
        return 2

    if FRAMES.exists():
        shutil.rmtree(FRAMES)
    FRAMES.mkdir(parents=True, exist_ok=True)
    MEDIA.mkdir(parents=True, exist_ok=True)

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-gpu")
    options.add_argument(f"--window-size={WIDTH},{HEIGHT}")
    options.add_argument("--hide-scrollbars")
    driver = webdriver.Chrome(options=options)
    wait = WebDriverWait(driver, 40)

    try:
        print("capturing the web workbench…")
        driver.get(BASE_URL)
        wait.until(EC.presence_of_element_located((By.ID, "analyze-form")))
        time.sleep(1.2)

        # 1. Hero
        scroll_to(driver, 0)
        time.sleep(0.6)
        for _ in range(18):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.06)
        save_screenshot(driver, "01-workbench-home.png")

        # 2. Workbench with a sample selected
        scroll_to(driver, 430)
        time.sleep(0.5)
        chip = wait.until(
            EC.element_to_be_clickable(
                (By.XPATH, "//button[contains(@class,'sample-chip')][contains(.,'Blurred')]")
            )
        )
        click_sample(driver, wait, "Blurred")
        time.sleep(0.6)
        for _ in range(10):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.06)
        save_screenshot(driver, "02-sample-selected.png")

        # 3. Analysis running
        analyze = driver.find_element(By.ID, "analyze-btn")
        wait.until(lambda d: not analyze.get_attribute("disabled"))
        analyze.click()
        time.sleep(1.0)
        for _ in range(8):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.12)

        # 4. Result card: raw OCR
        wait.until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, ".result-card:not(.result-error) .js-ocr-text")
            )
        )
        wait.until(
            lambda d: d.find_element(By.CSS_SELECTOR, ".js-ocr-text").get_attribute("textContent").strip()
            != ""
        )
        driver.execute_script(
            "document.querySelector('.result-card').scrollIntoView({block:'start'});"
        )
        time.sleep(0.8)
        for _ in range(18):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.06)
        save_screenshot(driver, "03-result-ocr.png")

        # 5. Code view tab
        driver.find_elements(By.CSS_SELECTOR, ".tab")[1].click()
        time.sleep(0.7)
        for _ in range(14):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.06)
        save_screenshot(driver, "04-result-code.png")

        # 6. AI guesses tab (honesty panel)
        driver.find_elements(By.CSS_SELECTOR, ".tab")[2].click()
        time.sleep(0.7)
        for _ in range(10):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.06)
        save_screenshot(driver, "05-ai-guesses-tab.png")

        # 7. Provenance / OCR passes expanded
        driver.find_elements(By.CSS_SELECTOR, ".tab")[0].click()
        time.sleep(0.4)
        details = driver.find_elements(By.CSS_SELECTOR, ".pass-details")
        if details:
            driver.execute_script("arguments[0].open = true;", details[0])
        time.sleep(0.8)
        driver.execute_script(
            "document.querySelector('.pass-details').scrollIntoView({block:'center'});"
        )
        time.sleep(0.6)
        for _ in range(12):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.06)
        save_screenshot(driver, "06-provenance-passes.png")

        # 8. Opaque redaction warning
        driver.execute_script("window.scrollTo(0, 0);")
        time.sleep(0.4)
        js_click(driver, driver.find_element(By.ID, "clear-btn"))
        time.sleep(0.5)
        click_sample(driver, wait, "Redacted")
        time.sleep(0.5)
        analyze = driver.find_element(By.ID, "analyze-btn")
        wait.until(lambda d: not analyze.get_attribute("disabled"))
        js_click(driver, analyze)
        wait.until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, ".banner-critical")
            )
        )
        time.sleep(0.8)
        driver.execute_script(
            "document.querySelector('.result-card').scrollIntoView({block:'start'});"
        )
        time.sleep(0.7)
        for _ in range(16):
            frame(driver, len(list(FRAMES.glob("ui_*.png"))), hold=0.06)
        save_screenshot(driver, "07-opaque-redaction-warning.png")

        print("capturing terminal output…")
        doctor = run_command([sys.executable, "-m", "blurx", "doctor"])
        terminal_frame(["$ blurx doctor", ""] + doctor[:18], 9001, "blurx doctor")

        analyse = run_command(
            [
                sys.executable,
                "-m",
                "blurx",
                "analyze",
                "blurx/web/static/samples/code-clean.png",
                "--out",
                "/tmp/opencode/bx-readme-out",
            ]
        )
        terminal_frame(
            ["$ blurx analyze screenshot.png --out blurx-output", ""] + analyse[:16],
            9002,
            "blurx analyze",
        )

        analyse_all = run_command(
            [
                sys.executable,
                "-m",
                "blurx",
                "analyze",
                "blurx/web/static/samples",
                "--out",
                "/tmp/opencode/bx-readme-out-all",
            ]
        )
        terminal_frame(
            ["$ blurx analyze ./samples --out blurx-output", ""] + analyse_all[:16],
            9003,
            "batch mode",
        )
        return 0
    finally:
        driver.quit()


if __name__ == "__main__":
    raise SystemExit(main())
