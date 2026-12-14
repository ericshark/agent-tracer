"""Headless Playwright E2E smoke test covering full Phase 1–4 platform workflows.

Expects an already-seeded API server and `vite preview` server running at
`E2E_WEB_URL` (default http://127.0.0.1:4173) and `E2E_API_URL`
(default http://127.0.0.1:8000).
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.request
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

WEB_URL = os.environ.get("E2E_WEB_URL", "http://127.0.0.1:4173").rstrip("/")
API_URL = os.environ.get("E2E_API_URL", "http://127.0.0.1:8000").rstrip("/")
DEMO_EMAIL = os.environ.get("E2E_EMAIL", "demo@agenttracer.dev")
DEMO_PASSWORD = os.environ.get("E2E_PASSWORD", "demo-password")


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

        # 3. Projects -> Overview + Saved Views
        page.wait_for_selector("text=Travel Concierge", timeout=15_000)
        page.get_by_text("Last run ", exact=False).first.wait_for(timeout=15_000)
        page.get_by_text("Travel Concierge").first.click()
        page.wait_for_selector("table tbody tr", timeout=15_000)
        _assert_no_overflow(page, "overview-desktop")

        # Save a view pill and delete it cleanly
        page.get_by_role("button", name="+ Save view").click()
        page.get_by_label("Saved view name").fill("E2E View")
        page.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_selector("text=E2E View", timeout=10_000)
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "overview-desktop.png"))
        page.get_by_role("button", name="Delete view E2E View").click()

        # 4. Global Span Search popover -> jump to trace span
        page.get_by_role("button", name="Spans", exact=True).click()
        span_input = page.get_by_label("Search spans")
        span_input.fill("itinerary")
        page.wait_for_selector('[aria-label="Span search results"] a', timeout=15_000)
        page.locator('[aria-label="Span search results"] a').first.click()
        page.wait_for_selector('[role="tree"]', timeout=15_000)
        _assert_no_overflow(page, "trace-detail-desktop")

        trace_url = page.url.split("?")[0]
        overview_url = trace_url.split("/traces/")[0]

        # 5. Select an LLM span -> Single Replay & Side-by-Side Compare
        items = page.locator('[role="treeitem"]')
        count = items.count()
        assert count > 0, "Waterfall rendered no tree items"
        replay_tab = page.get_by_role("tab", name="Replay", exact=True)
        for i in range(count):
            items.nth(i).click()
            if replay_tab.is_visible():
                break
        assert replay_tab.is_visible(), "No replayable LLM span found in trace waterfall"

        replay_tab.click()
        page.get_by_role("button", name="▶ Replay step").click()
        page.wait_for_selector("text=✓ completed", timeout=15_000)

        page.get_by_role("tab", name="Side-by-side compare").click()
        page.get_by_role("button", name="▶ Compare 2 models").click()
        page.wait_for_selector("text=✓ ok", timeout=15_000)
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "trace-replay-compare-desktop.png"))

        # 6. Sessions & Users -> Session Detail
        sessions_url = f"{overview_url}/sessions"
        page.goto(sessions_url, wait_until="domcontentloaded")
        page.wait_for_selector("table tbody tr", timeout=15_000)
        _assert_no_overflow(page, "sessions-desktop")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "sessions-desktop.png"))

        page.get_by_role("tab", name="Users", exact=True).click()
        page.wait_for_selector("table tbody tr", timeout=15_000)
        _assert_no_overflow(page, "users-desktop")

        page.get_by_role("tab", name="Sessions", exact=True).click()
        page.wait_for_selector("table tbody tr a", timeout=15_000)
        page.locator("table tbody tr a").first.click()
        page.wait_for_selector("text=Inspect waterfall", timeout=15_000)
        _assert_no_overflow(page, "session-detail-desktop")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "session-detail-desktop.png"))

        # 7. Playground multi-model run
        playground_url = f"{overview_url}/playground"
        page.goto(playground_url, wait_until="domcontentloaded")
        page.wait_for_selector("text=Model targets", timeout=15_000)
        page.get_by_role("button", name="▶ Run across 2 models").click()
        page.wait_for_selector("text=✓ ok", timeout=15_000)
        _assert_no_overflow(page, "playground-desktop")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "playground-desktop.png"))

        # 8. Evaluators -> Online Eval auto-run modal
        evaluators_url = f"{overview_url}/evaluators"
        page.goto(evaluators_url, wait_until="domcontentloaded")
        page.wait_for_selector("text=Auto-run:", timeout=15_000)
        page.locator("button", has_text="Auto-run:").first.click()
        page.wait_for_selector("text=Save auto-run rule", timeout=10_000)
        page.get_by_role("button", name="Save auto-run rule").click()
        page.wait_for_selector("text=Auto-run: 100%", timeout=10_000)
        _assert_no_overflow(page, "evaluators-desktop")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "evaluators-desktop.png"))

        # 9. Settings -> Gemini option, Alerts UI, quickstart tabs
        settings_url = f"{overview_url}/settings"
        page.goto(settings_url, wait_until="domcontentloaded")
        page.wait_for_selector("text=Instrument your app", timeout=15_000)
        page.wait_for_selector("text=Real-time webhook alerts", timeout=15_000)
        assert "Google Gemini" in page.content()
        _assert_no_overflow(page, "settings-desktop")
        py_tab = page.get_by_role("tab", name="Python", exact=True)
        ts_tab = page.get_by_role("tab", name="TypeScript", exact=True)
        otel_tab = page.get_by_role("tab", name="OpenTelemetry", exact=True)
        assert py_tab.get_attribute("aria-selected") == "true"
        assert "instrument_openai" in page.locator('[role="tabpanel"]').inner_text()
        ts_tab.click()
        assert ts_tab.get_attribute("aria-selected") == "true"
        assert "@agent-tracer/sdk" in page.locator('[role="tabpanel"]').inner_text()
        otel_tab.click()
        assert otel_tab.get_attribute("aria-selected") == "true"
        assert "http/protobuf" in page.locator('[role="tabpanel"]').inner_text()
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "settings-desktop.png"))

        # 10. Team & Audit Log page
        team_url = f"{overview_url}/team"
        page.goto(team_url, wait_until="domcontentloaded")
        page.wait_for_selector("text=Members", timeout=15_000)
        page.wait_for_selector("text=Audit log", timeout=15_000)
        for existing_account in (True, False):
            email = f"audit-invite-{uuid.uuid4().hex[:8]}@example.com"
            password = "a-local-e2e-password"
            page.get_by_placeholder("teammate@company.com").fill(email)
            page.get_by_role("button", name="Create invite link").click()
            link = page.locator("code").filter(has_text=f"{WEB_URL}/team?accept=")
            page.get_by_text(email, exact=True).first.wait_for(timeout=15_000)
            invite_url = link.inner_text()

            recipient = browser.new_context()
            if existing_account:
                registration = recipient.request.post(
                    f"{WEB_URL}/api/auth/register",
                    headers={"Origin": WEB_URL},
                    data={"email": email, "name": "E2E Invitee", "password": password},
                )
                assert registration.status == 201
                recipient.clear_cookies()
            invite_page = recipient.new_page()
            invite_page.goto(invite_url, wait_until="domcontentloaded")
            if not existing_account:
                invite_page.get_by_role("button", name="No account yet? Create one").click()
                invite_page.get_by_label("Name", exact=True).fill("E2E Invitee")
            invite_page.get_by_label("Email", exact=True).fill(email)
            invite_page.get_by_label("Password", exact=True).fill(password)
            login_action = "Sign in" if existing_account else "Create account"
            invite_page.get_by_role("button", name=login_action, exact=True).click()
            invite_page.wait_for_url(invite_url)
            invite_page.get_by_role("button", name="Accept invite").click()
            invite_page.get_by_text("Joined ", exact=False).wait_for(timeout=15_000)
            recipient.close()

        page.wait_for_selector("table tbody td:has-text('org.invite_created')", timeout=15_000)
        _assert_no_overflow(page, "team-desktop")
        if screenshot_dir is not None:
            page.screenshot(path=str(screenshot_dir / "team-desktop.png"))

        # 11. Mobile viewport checks (390x844)
        page.set_viewport_size({"width": 390, "height": 844})
        for label, url, wait_sel in (
            ("overview-mobile", overview_url, "table tbody tr"),
            ("sessions-mobile", sessions_url, "table tbody tr"),
            ("playground-mobile", playground_url, "text=Model targets"),
            ("trace-detail-mobile", trace_url, '[role="tree"]'),
            ("evaluators-mobile", evaluators_url, "text=Auto-run:"),
            ("settings-mobile", settings_url, "text=Real-time webhook alerts"),
            ("team-mobile", team_url, "text=Audit log"),
        ):
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_selector(wait_sel, timeout=15_000)
            _assert_no_overflow(page, label)
            if screenshot_dir is not None:
                page.screenshot(path=str(screenshot_dir / f"{label}.png"))

        page.set_viewport_size({"width": 320, "height": 720})
        page.goto(overview_url, wait_until="domcontentloaded")
        page.get_by_role("heading", name="Quality", exact=True).wait_for(timeout=15_000)
        _assert_no_overflow(page, "overview-320px")
        trace_search = page.get_by_label("Search traces", exact=True)
        trace_search.fill("concierge")
        page.wait_for_url("**?q=concierge")
        page.get_by_role("button", name="Spans", exact=True).click()
        page.get_by_label("Search spans").fill("itinerary")
        page.wait_for_selector('[aria-label="Span search results"] a', timeout=15_000)
        _assert_no_overflow(page, "span-search-320px")
        page.get_by_role("button", name="Traces", exact=True).click()
        assert trace_search.input_value() == "concierge"
        trace_search.clear()
        page.wait_for_url(overview_url)
        compare = page.get_by_role("button", name="Compare", exact=True).first
        compare.wait_for()
        assert compare.evaluate("el => el.getBoundingClientRect().right <= innerWidth")
        compare.click()
        page.get_by_role("button", name="Base ✓").click()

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
