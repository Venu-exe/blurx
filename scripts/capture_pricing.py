"""Capture the /pricing page for the README (real UI, nothing mocked).

    BLURX_MEDIA_URL=https://<your-host> .venv/bin/python scripts/capture_pricing.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs" / "media"
BASE_URL = os.environ.get("BLURX_MEDIA_URL", "http://127.0.0.1:8000").rstrip("/")
WIDTH, HEIGHT = 1440, 1500


def main() -> int:
    MEDIA.mkdir(parents=True, exist_ok=True)

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-gpu")
    options.add_argument(f"--window-size={WIDTH},{HEIGHT}")
    options.add_argument("--hide-scrollbars")
    driver = webdriver.Chrome(options=options)

    try:
        driver.get(f"{BASE_URL}/pricing")
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.ID, "claim-form"))
        )
        time.sleep(1.5)
        driver.execute_script("window.scrollTo(0, 0);")
        time.sleep(0.4)
        target = MEDIA / "08-pricing.png"
        driver.save_screenshot(str(target))
        print(f"wrote {target.relative_to(ROOT)}")
    finally:
        driver.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
