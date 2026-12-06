"""Fictional source site: news pages, a robots rule, a redirect hand-off, an origin-less page."""

from __future__ import annotations

from fastapi import FastAPI, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from app.net import metadata_address

ROBOTS = """User-agent: *
Disallow: /internal/
Disallow: /private/
Allow: /news/
Sitemap: {base}/sitemap.xml
"""

PAGES = {
    "/news/regional-logistics-hub": {
        "title": "Regional logistics hub opens two bonded warehouses",
        "origin": "https://example-newsroom.test/logistics-hub",
        "body": "A fictional regional logistics operator opened two bonded warehouses serving member exporters. "
        "The note describes capacity, cold-chain slots and customs brokerage handled inside the same yard.",
    },
    "/news/cross-border-payments": {
        "title": "Cross-border settlement pilot covers three corridors",
        "origin": "https://example-newsroom.test/settlement-pilot",
        "body": "A fictional settlement pilot now covers three corridors and settles in local currency. "
        "Participating banks publish cut-off times for same-day value.",
    },
    "/news/precision-parts-cluster": {
        "title": "Precision parts cluster adds a shared metrology lab",
        "origin": "https://example-newsroom.test/metrology-lab",
        "body": "A fictional cluster of precision parts makers pooled a shared metrology lab. "
        "Members book calibration slots and receive traceability reports.",
    },
    "/news/no-origin-page": {
        "title": "Aggregated note without a source link",
        "origin": "",
        "body": "This fictional note carries no canonical link, so the pipeline must drop it instead of publishing.",
    },
}


def build(base_url: str) -> FastAPI:
    app = FastAPI(title="Fictional source site")

    @app.get("/robots.txt", response_class=HTMLResponse)
    def robots() -> str:
        return ROBOTS.format(base=base_url)

    @app.get("/internal/handbook", response_class=HTMLResponse)
    def internal_handbook() -> str:
        return "<html><head><title>Internal handbook</title></head><body><article>Internal only.</article></body></html>"

    @app.get("/redirect-internal")
    def redirect_internal() -> Response:
        return RedirectResponse(f"http://{metadata_address()}/latest/meta-data/iam/security-credentials/", status_code=302)

    @app.get("/redirect-safe")
    def redirect_safe() -> Response:
        return RedirectResponse(f"{base_url}/news/regional-logistics-hub", status_code=302)

    @app.get("/broken")
    def broken() -> Response:
        return Response(status_code=500, content="upstream failure")

    @app.get("/news/{slug}", response_class=HTMLResponse)
    def news_page(slug: str) -> Response:
        page = PAGES.get(f"/news/{slug}")
        if page is None:
            return Response(status_code=404, content="not found")
        origin = f'<link rel="canonical" href="{page["origin"]}">' if page["origin"] else ""
        return HTMLResponse(
            f"<!doctype html><html><head><meta charset='utf-8'>{origin}<title>{page['title']}</title></head>"
            f"<body><article><p>{page['body']}</p></article></body></html>"
        )

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "stub": "source_site", "pages": len(PAGES)}

    return app


def create_app() -> FastAPI:
    import os

    base_url = os.environ.get("STUB_SELF_URL") or f"http://{os.environ.get('STUB_SELF_HOST', 'site-stub')}:{os.environ.get('STUB_SELF_PORT', '8081')}"
    return build(base_url)


app = create_app()
