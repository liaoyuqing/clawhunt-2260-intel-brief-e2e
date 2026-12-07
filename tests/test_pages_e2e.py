"""AC3: three browser flows driven by Playwright.

When APP_UNDER_TEST_URL is exported the flows drive the orchestrated stack: the
very application image the compose file starts, reached over HTTP, crawling the
site stub container. Without it the module starts the application object in this
process on a free port, so a machine with no container runtime still gets the
same three flows. Screenshots land in the evidence directory for the report.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import httpx
import pytest
import uvicorn

from app.net import free_port, loopback, wait_for
from tests.helpers import STAFF, SUPERVISOR, Api

SCREENSHOTS = Path(os.environ.get("E2E_SCREENSHOT_DIR", Path(__file__).resolve().parents[1] / "evidence" / "screenshots"))

# Set by the orchestrated run: the application container and the address the
# site stub answers on inside the compose network. Both are empty locally. The
# application is addressed by its dotted compose alias, because Chromium turns a
# plain http navigation to a single label host into a TLS attempt.
APP_UNDER_TEST_URL = os.environ.get("APP_UNDER_TEST_URL", "").strip()
SITE_PUBLIC_URL = os.environ.get("STUB_SITE_PUBLIC_URL", "").strip()


@pytest.fixture(scope="session")
def live_url(request):
    """The base URL the browser drives: the container, or a local server."""
    if APP_UNDER_TEST_URL:
        yield APP_UNDER_TEST_URL
        return
    live = request.getfixturevalue("app")
    port = free_port()
    config = uvicorn.Config(live, host=loopback(), port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="app-under-test")
    thread.start()
    if not wait_for(port, timeout=40):
        raise RuntimeError("application under test did not become ready")
    try:
        yield f"http://{loopback()}:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=15)


@pytest.fixture(scope="session")
def site_url(request):
    """The source site address the application under test can reach."""
    if SITE_PUBLIC_URL:
        return SITE_PUBLIC_URL
    return request.getfixturevalue("stub_stack")["site"]


@pytest.fixture(scope="session")
def live_api(live_url):
    """HTTP client for the same application the browser is driving."""
    client = httpx.Client(base_url=live_url, timeout=30.0)
    api = Api(client)
    api.seed()
    yield api
    client.close()


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    # Two flags matter when the browser drives the stack instead of a process on
    # this machine: --no-proxy-server keeps it off whatever proxy the build
    # machine exports, and disabling the HTTPS upgrade features stops Chromium
    # from promoting a plain http navigation on a single-label host to TLS,
    # which the plain application port answers with a protocol error.
    with sync_playwright() as runtime:
        engine = runtime.chromium.launch(
            headless=True,
            args=[
                "--disable-dev-shm-usage",
                "--no-proxy-server",
                "--disable-features=HttpsUpgrades,HttpsFirstModeV2,HttpsFirstBalancedModeAutoEnable",
            ],
        )
        yield engine
        engine.close()


@pytest.fixture()
def page(browser, live_url):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
    allowed = [live_url.rstrip("/") + "/", "data:", "about:", "blob:"]
    if SITE_PUBLIC_URL:
        allowed.append(SITE_PUBLIC_URL.rstrip("/") + "/")

    def only_local(route):
        # Every request is checked against the orchestrator before it goes out, so
        # the browser cannot pull fonts, scripts or pixels from the public internet.
        target = route.request.url
        if any(target.startswith(prefix) for prefix in allowed):
            route.continue_()
        else:
            route.abort("blockedbyclient")

    context.route("**/*", only_local)
    page = context.new_page()
    page.set_default_timeout(20000)
    yield page
    context.close()


def shoot(page, name: str) -> str:
    target = SCREENSHOTS / f"{name}.png"
    page.screenshot(path=str(target), full_page=True)
    return str(target)


def reviewed_row(page, item_id: str):
    """The queue row for one item: the stack keeps data between cases."""
    return page.locator(f'li.queue-row[data-item-id="{item_id}"]')


def test_page_create_source(live_url, page, live_api, site_url):
    page.goto(f"{live_url}/ui/sources/new")
    page.fill("#name", "Fictional metro business daily")
    page.fill("#base_url", site_url)
    page.fill("#crawl_paths", "/news/regional-logistics-hub,/news/cross-border-payments")
    page.click("#submit-source")

    page.wait_for_selector("#created-panel")
    assert "Fictional metro business daily" in page.inner_text("#created-name")
    assert page.inner_text("#created-paths") == "/news/regional-logistics-hub,/news/cross-border-payments"
    shoot(page, "01-source-created")

    created = page.get_attribute("#created-panel", "data-source-id")
    assert created
    page.goto(f"{live_url}/")
    page.wait_for_selector(f'li[data-source-id="{created}"]')
    assert "Fictional metro business daily" in page.inner_text(f'li[data-source-id="{created}"]')
    shoot(page, "02-source-listed")


def test_page_review_submission(live_url, page, live_api, site_url):
    source = live_api.create_source("Fictional review wire", site_url, ["/news/precision-parts-cluster"])
    live_api.crawl()
    mine = [row for row in live_api.items("pending_review") if row["source_id"] == source["id"]]
    assert len(mine) == 1, mine
    item = mine[0]

    page.goto(f"{live_url}/ui/review")
    row = reviewed_row(page, item["id"])
    row.wait_for()
    assert "Precision parts cluster" in row.locator("h2.item-title").inner_text()
    shoot(page, "03-review-queue")

    row.locator(".note").fill("Numbers match the original note")
    row.locator(".approve-btn").click()
    page.wait_for_selector("#review-result")
    assert page.inner_text("#review-actor") == STAFF
    assert page.inner_text("#review-item-status") == "reviewed"
    shoot(page, "04-review-submitted")


def test_page_brief_approval(live_url, page, live_api, site_url):
    source = live_api.create_source("Fictional brief wire", site_url, ["/news/cross-border-payments"])
    live_api.crawl()
    mine = [row for row in live_api.items("pending_review") if row["source_id"] == source["id"]]
    assert len(mine) == 1, mine
    live_api.review_and_approve(mine[0]["id"])

    brief = live_api.weekly_brief()
    if brief["status"] != "draft":
        # The stack keeps its data between cases, so a week already carries a
        # finished brief: move the business clock on and draft the next one.
        live_api.advance(days=7)
        brief = live_api.weekly_brief()
    assert brief["status"] == "draft", brief

    page.goto(f"{live_url}/ui/briefs/{brief['brief_id']}")
    page.wait_for_selector(".approve-brief-btn")
    assert "Cross-border settlement pilot" in page.inner_text(".brief-items")
    shoot(page, "05-brief-pending")

    page.click(".approve-brief-btn")
    page.wait_for_selector("#brief-approved")
    assert page.inner_text("#approved-status") == "approved"
    assert int(page.inner_text("#approved-items")) >= 1
    shoot(page, "06-brief-approved")

    page.goto(f"{live_url}/ui/briefs")
    status = page.locator(f'li.brief-row[data-brief-id="{brief["brief_id"]}"] .brief-status')
    status.wait_for()
    assert status.inner_text().strip() == "approved"

    detail = live_api.brief_detail(brief["brief_id"])
    assert detail["status"] == "approved"
    assert detail["approved_by"] == SUPERVISOR