"""Headless Playwright E2E smoke test: boot -> seed -> login -> overview -> waterfall -> replay.

Expects an already-seeded API server and `vite preview` server running at
`E2E_WEB_URL` (default http://127.0.0.1:4173) and `E2E_API_URL`
(default http://127.0.0.1:8000).
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

WEB_URL = os.environ.get("E2E_WEB_URL", "http://127.0.0.1:4173").rstrip("/")
API_URL = os.environ.get("E2E_API_URL", "http://127.0.0.1:8000").rstrip("/")
DEMO_EMAIL = os.environ.get("E2E_EMAIL", "demo@agenttracer.dev")
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "demo-password")


def _check_ready() -> None:
    with urllib.request.urlopen(f"{API_URL}/readyz", timeout=5) as resp:
        assert resp.status == 200, f"/readyz returned {resp.status}"


def _assert_no_overflow(page, label: str) -> None:
    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 1, f"Horizontal overflow on {label}: {overflow}px"


def run(screenshot_dir: Path | None = None) -> None:
    _check_ready()
    if screenshot_dir is not None:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    page_errors: list[str] = []
    bad_responses: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on("pageerror", lambda err: page_errors.append(str(err)))

        def on_response(resp):
            url = resp.url
            # Ignore expected unauthenticated probe on landing/login
            if resp.status >= 400 and not (
                resp.status == 401 and url.endswith("/api/auth/me")
            ):
                bad_responses.append(f"{resp.status} {url}")

        page.on("response", on_response)

        # 1. Landing page
        page.goto(f"{WEB_URL}/", wait_until="domcontentloaded")
        page.wait_for_selector("h1", timeout=10_000)
        _assert_no_overflow(page, "landing-desktop")

        # 2. Login
        page.goto(f"{WEB_URL}/login", wait_until="domcontentloaded")
        page.locator('input[type="email"]').fill(DEMO_EMAIL)
        page.locator('input[type="password"]').fill(DEMO_PASSWORD)
        page.get_by_role("button", name="Sign in").click()

        # 3. Projects -> Overview
        page.wait_for_selector("text=Travel Concierge", timeout=15_000)
        page.get_by_text("Travel Concierge").first.click()
        page.wait_for_selector("table tbody tr", timeout=15_000)
        _assert_no_overflow(page, "overview-desktop")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "overview-desktop.png"))

        # 4. Trace waterfall -> pick an LLM span -> simulated replay
        page.locator("table tbody tr a").first.click()
        page.wait_for_selector('[role="tree"]', timeout=15_000)
        _assert_no_overflow(page, "trace-detail-desktop")

        # Select an LLM span in the waterfall tree (one that enables the Replay tab)
        items = page.locator('[role="treeitem"]')
        count = items.count()
        assert count > 0, "Waterfall rendered no tree items"
        replay_tab = page.get_by_role("tab", name="Replay", exact=True)
        for i in range(count):
            items.nth(i).click()
            if replay_tab.is_visible():
                break
        assert replay_tab.is_visible(), "No replayable LLM span found in trace waterfall"

        # Open Replay tab and trigger a simulated replay
        replay_tab.click()
        page.get_by_role("button", name="▶ Replay step").click()
        page.wait_for_selector("text=✓ completed", timeout=15_000)
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "trace-replay-desktop.png"))

        trace_url = page.url
        overview_url = trace_url.split("/traces/")[0]
        settings_url = f"{overview_url}/settings"

        # 5. Settings quickstart tabs (Python / TypeScript / OpenTelemetry)
        page.goto(settings_url, wait_until="domcontentloaded")
        page.wait_for_selector("text=Instrument your app", timeout=15_000)
        _assert_no_overflow(page, "settings-desktop")
        py_tab = page.get_by_role("tab", name="Python", exact=True)
        ts_tab = page.get_by_role("tab", name="TypeScript", exact=True)
        otel_tab = page.get_by_role("tab", name="OpenTelemetry", exact=True)
        assert py_tab.get_attribute("aria-selected") == "true"
        assert "instrument_openai" in page.locator('[role="tabpanel"]').inner_text()
        ts_tab.click()
        assert ts_tab.get_attribute("aria-selected") == "true"
        assert "@agent-tracer/sdk" in page.locator('[role="tabpanel"]').inner_text()
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "settings-desktop.png"))
        otel_tab.click()
        assert otel_tab.get_attribute("aria-selected") == "true"
        assert "http/protobuf" in page.locator('[role="tabpanel"]').inner_text()

        # 6. Mobile viewport checks (390x844)
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(overview_url, wait_until="domcontentloaded")
        page.wait_for_selector("table tbody tr", timeout=15_000)
        _assert_no_overflow(page, "overview-mobile")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "overview-mobile.png"))

        page.goto(trace_url, wait_until="domcontentloaded")
        page.wait_for_selector('[role="tree"]', timeout=15_000)
        _assert_no_overflow(page, "trace-detail-mobile")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "trace-detail-mobile.png"))

        page.goto(settings_url, wait_until="domcontentloaded")
        page.wait_for_selector("text=Instrument your app", timeout=15_000)
        _assert_no_overflow(page, "settings-mobile")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "settings-mobile.png"))

        browser.close()

    assert not page_errors, f"Unexpected JS page errors: {page_errors}"
    assert not bad_responses, f"Unexpected HTTP 4xx/5xx responses: {bad_responses}"
    print("E2E smoke check passed cleanly.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot-dir", type=Path, default=None)
    args = parser.parse_args()
    run(args.screenshot_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
