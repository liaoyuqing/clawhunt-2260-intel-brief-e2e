"""AC3: three browser flows driven by Playwright against the live server.

The server under test is the very same application object the API suite uses,
started on a free port with the stub stack bound through the alias transport.
Screenshots are written to the evidence directory for the run report.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
import uvicorn

from app.net import free_port, loopback, wait_for
from tests.helpers import STAFF, SUPERVISOR

SCREENSHOTS = Path(os.environ.get("E2E_SCREENSHOT_DIR", Path(__file__).resolve().parents[1] / "evidence" / "screenshots"))


@pytest.fixture(scope="session")
def live_server(app):
    port = free_port()
    config = uvicorn.Config(app, host=loopback(), port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="app-under-test")
    thread.start()
    if not wait_for(port, timeout=40):
        raise RuntimeError("application under test did not become ready")
    yield f"http://{loopback()}:{port}"
    server.should_exit = True
    thread.join(timeout=15)


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as runtime:
        engine = runtime.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
        yield engine
        engine.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    page = context.new_page()
    page.set_default_timeout(15000)
    yield page
    context.close()


def shoot(page, name: str) -> str:
    target = SCREENSHOTS / f"{name}.png"
    page.screenshot(path=str(target), full_page=True)
    return str(target)


def test_page_create_source(live_server, page, api):
    page.goto(f"{live_server}/ui/sources/new")
    page.fill("#name", "Fictional metro business daily")
    page.fill("#base_url", "http://site-stub.example")
    page.fill("#crawl_paths", "/news/regional-logistics-hub,/news/cross-border-payments")
    page.click("#submit-source")

    page.wait_for_selector("#created-panel")
    assert "Fictional metro business daily" in page.inner_text("#created-name")
    assert page.inner_text("#created-paths") == "/news/regional-logistics-hub,/news/cross-border-payments"
    shoot(page, "01-source-created")

    page.goto(f"{live_server}/")
    page.wait_for_selector("[data-source-id]")
    assert "Fictional metro business daily" in page.inner_text("main")
    shoot(page, "02-source-listed")


def test_page_review_submission(live_server, page, api, stub_stack):
    source = api.create_source("Fictional review wire", stub_stack["site"], ["/news/precision-parts-cluster"])
    api.crawl()

    page.goto(f"{live_server}/ui/review")
    page.wait_for_selector(".queue-row")
    assert page.locator(".queue-row").count() == 1
    assert "Precision parts cluster" in page.inner_text(".item-title")
    shoot(page, "03-review-queue")

    page.fill(".queue-row .note", "Numbers match the original note")
    page.click(".queue-row .approve-btn")
    page.wait_for_selector("#review-result")
    assert page.inner_text("#review-actor") == STAFF
    assert page.inner_text("#review-item-status") == "reviewed"
    shoot(page, "04-review-submitted")


def test_page_brief_approval(live_server, page, api, stub_stack):
    api.create_source("Fictional brief wire", stub_stack["site"], ["/news/cross-border-payments"])
    api.crawl()
    item = api.items("pending_review")[0]
    api.review_and_approve(item["id"])
    api.weekly_brief()

    page.goto(f"{live_server}/ui/briefs")
    page.wait_for_selector(".brief-row")
    assert page.inner_text(".brief-status").strip() == "draft"
    shoot(page, "05-brief-pending")

    page.click(".brief-row .approve-brief-btn")
    page.wait_for_selector("#brief-approved")
    assert page.inner_text("#approved-status") == "approved"
    assert page.inner_text("#approved-items") == "1"
    shoot(page, "06-brief-approved")

    page.goto(f"{live_server}/ui/briefs")
    page.wait_for_selector(".brief-row")
    assert page.inner_text(".brief-status").strip() == "approved"
