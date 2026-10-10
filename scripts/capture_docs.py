"""Captures documentation screenshots of the running panel.

Usage (backend on :8000 and Vite on :5173 must be running):
    python scripts/capture_docs.py

Re-run after UI changes to refresh docs/images/.
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
OUT = Path(__file__).resolve().parents[1] / "docs" / "images"
SUPERUSER = ("admin", "admin12345")
CM = ("anna", "cm12345")


def login(page, username: str, password: str) -> None:
    page.goto(f"{BASE}/login")
    page.wait_for_selector("#username")
    page.fill("#username", username)
    page.fill("#password", password)
    page.click("button[type=submit]")
    page.wait_for_url(lambda url: "/login" not in url, timeout=15000)
    page.wait_for_timeout(1200)  # let data load + animations settle


def shot(page, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{name}.png"))
    print(f"  ✓ {name}.png")


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()

        print("login page")
        page.goto(f"{BASE}/login")
        page.wait_for_selector("#username")
        page.wait_for_timeout(800)
        shot(page, "01-login")

        print("superuser")
        login(page, *SUPERUSER)
        shot(page, "02-superuser-overview")

        page.goto(f"{BASE}/cms")
        page.wait_for_timeout(1200)
        shot(page, "03-superuser-managers")

        # open the first CM card → detail page with the reaction chart
        link = page.locator('a[href^="/cms/"]').first
        if link.count():
            link.click()
            page.wait_for_timeout(2000)
            shot(page, "04-cm-detail-day")
            for label, name in (("Неделя", "05-cm-detail-week"), ("Месяц", "06-cm-detail-month")):
                tab = page.get_by_role("tab", name=label).first
                if tab.count():
                    tab.click()
                    page.wait_for_timeout(1600)
                    shot(page, name)

        print("community manager")
        ctx.clear_cookies()
        login(page, *CM)
        shot(page, "07-cm-dashboard")

        page.goto(f"{BASE}/tickets")
        page.wait_for_timeout(1200)
        shot(page, "08-cm-tickets")

        ticket = page.locator("main button").filter(has_text="@").first
        if ticket.count():
            ticket.click()
            page.wait_for_timeout(1800)
            shot(page, "09-ticket-dialog")

        browser.close()
    print(f"\nSaved to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
