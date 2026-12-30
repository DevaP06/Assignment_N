"""Browser run of the golden demo. Opt in: $env:MOCKFLOW_UI=1; pytest tests/test_ui.py (needs playwright + Chrome)."""
import os
import threading
import time

import httpx
import pytest
import uvicorn

from backend.app.main import create_app

from .conftest import example, no_network

pytestmark = pytest.mark.skipif(not os.environ.get("MOCKFLOW_UI"), reason="set MOCKFLOW_UI=1 for the browser test")
SHOTS = os.environ.get("MOCKFLOW_SHOTS")


def serve(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return server


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.problems = []
        page.on("pageerror", lambda e: page.problems.append(str(e)))
        yield page
        browser.close()


def shot(page, name):
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def test_golden_demo(tmp_path, page):
    from playwright.sync_api import expect
    server = serve(create_app(tmp_path / "ui.db", transport=httpx.MockTransport(no_network)), 8765)
    try:
        page.goto("http://127.0.0.1:8765")
        expect(page.get_by_text("Live generation is off")).to_be_visible()
        expect(page.get_by_role("button", name="Generate")).to_be_disabled()
        shot(page, "1-builder")

        page.get_by_role("button", name="Use sample blueprint: Rail").click()
        expect(page.get_by_text("Bundled sample, no model call")).to_be_visible()
        expect(page.get_by_text("8 endpoints")).to_be_visible()
        shot(page, "2-review")

        page.get_by_text("Blueprint JSON").click()
        editor = page.get_by_label("Blueprint JSON")
        good = editor.input_value()
        editor.fill(good.replace('"ref:trains"', '"ref:planes"'))
        expect(page.get_by_role("button", name="Launch locally")).to_be_disabled()
        page.get_by_role("button", name="Validate edits").click()
        expect(page.get_by_text("Unknown resource 'planes'")).to_be_visible()
        editor.fill(good)
        page.get_by_role("button", name="Launch locally").click()

        send = page.get_by_role("button", name="Send request")
        status = page.locator(".status")
        seats = page.locator("td.counter")
        send.click()
        expect(status).to_have_text("201")
        expect(seats).to_have_text("1")
        page.locator(".endpoints button", has_text="POST/bookings").first.click()
        send.click()
        expect(seats).to_have_text("0")
        page.get_by_role("button", name="confirm", exact=True).click()
        expect(page.locator("tr[data-id] .tag")).to_have_text("CONFIRMED")
        page.locator(".endpoints button", has_text="POST/bookings").first.click()
        send.click()
        expect(status).to_have_text("409")
        expect(page.get_by_text("CAPACITY_EXHAUSTED").first).to_be_visible()
        cancel = page.get_by_role("button", name="cancel", exact=True)
        cancel.click()
        expect(seats).to_have_text("1")
        cancel.click()
        expect(status).to_have_text("409")
        expect(seats).to_have_text("1")
        shot(page, "3-playground")

        # A second client changes state; Refresh picks it up.
        base = page.locator(".url").first.inner_text()
        httpx.post(f"{base}/trains", json={"name": "From Postman", "seats": 5}).raise_for_status()
        page.get_by_role("button", name="Refresh", exact=True).click()
        expect(page.get_by_role("cell", name="From Postman")).to_be_visible()

        page.set_viewport_size({"width": 390, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        shot(page, "4-mobile")
        page.reload()
        expect(page.get_by_role("cell", name="From Postman")).to_be_visible()
        assert page.problems == []
    finally:
        server.should_exit = True


def test_simulated_generation_states(tmp_path, page):
    """Provider replies are simulated here; this is not evidence of a live Nugen call."""
    from playwright.sync_api import expect
    import json
    replies = ['{"clarification":"When is the unit taken?"}', "not json", json.dumps(example("library"))]

    def provider(request):
        if request.url.path.endswith("/models/base"):
            return httpx.Response(200, json={"models": [
                {"model_id": "sim-model", "model_name": "Simulated", "inference_ready": True}]})
        if request.url.path.endswith("/models/aligned"):
            return httpx.Response(404, json={"detail": "No aligned models found"})
        return httpx.Response(200, json={"choices": [{"message": {"content": replies.pop(0)}, "finish_reason": "stop"}]})

    server = serve(create_app(tmp_path / "g.db", api_key="k", transport=httpx.MockTransport(provider)), 8766)
    try:
        page.goto("http://127.0.0.1:8766")
        page.get_by_role("button", name="Library loans", exact=True).click()
        page.get_by_role("button", name="Refresh models").click()
        go = page.get_by_role("button", name="Generate")
        go.click()
        expect(page.get_by_text("When is the unit taken?")).to_be_visible()
        go.click()
        expect(page.get_by_text("MALFORMED_OUTPUT")).to_be_visible()
        assert "books" in page.get_by_label("Description").input_value()
        shot(page, "5-error")
        page.get_by_role("button", name="Ask the model to fix it").click()
        expect(page.get_by_text("After one repair")).to_be_visible()
        expect(page.get_by_text("Nugen base model")).to_be_visible()
        expect(page.get_by_text("sim-model")).to_be_visible()
        shot(page, "6-generated")
        assert page.problems == []
    finally:
        server.should_exit = True
