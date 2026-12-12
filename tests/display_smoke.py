"""Exercise the local Runtime and generated display preview with no hardware."""
import os
import shutil
import tempfile
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

from eco.api import create_app
from firmware.simulator import LABELS, preview, runtime_state, simulator
from tests.browser_smoke import mock_provider, serve
from tests.test_eco import provider


def check_runtime():
    upstream, _ = mock_provider()
    with tempfile.TemporaryDirectory() as directory, serve(upstream) as url, simulator() as tick:
        with serve(create_app(directory)) as origin:
            with httpx.Client(base_url=origin, headers={"X-ECO-Request": "1"}, trust_env=False,
                              timeout=15) as client:
                config = provider(base_url=url + "/v1", api_key="")
                client.post("/api/providers", json=config).raise_for_status()
                cid = client.post("/api/conversations").json()["id"]
                assert tick(0, "E1 1 " + runtime_state(client))[:2] == (True, "idle")
                with client.stream("POST", f"/api/conversations/{cid}/chat",
                                   json={"text": "长回答"}) as stream:
                    stream.raise_for_status()
                    lines = stream.iter_lines()
                    assert next(lines)
                    assert tick(500, "E1 2 " + runtime_state(client))[:2] == (True, "thinking")
                    assert any("三步" in line for line in lines)
                    list(lines)
                assert tick(9000, "E1 3 " + runtime_state(client))[:2] == (True, "idle")
        with httpx.Client(base_url=origin, trust_env=False) as client:
            assert tick(9500, "E1 4 " + runtime_state(client))[:2] == (True, "offline")


def check_preview():
    html = Path("artifacts/eco-eyes.html")
    with simulator() as tick:
        preview(tick, html)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("ECO_CHROMIUM") or shutil.which("chromium"))
        for width in (950, 390):
            page = browser.new_page(viewport={"width": width, "height": 780}, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_content(html.read_text(encoding="utf-8"))
            buttons = page.locator("nav button")
            assert buttons.count() == len(LABELS)
            for button in buttons.all():
                button.click()
                assert button.text_content() == page.locator("h1").text_content()
                assert button.get_attribute("aria-pressed") == "true"
            buttons.nth(2).click()
            assert page.evaluate("document.body.scrollWidth <= innerWidth")
            page.screenshot(path=f"artifacts/eyes-{width}.png", full_page=True)
            before = page.locator("svg path").first.get_attribute("d")
            page.locator("#pause").click()
            page.wait_for_function("initial => document.querySelector('svg path').getAttribute('d') !== initial",
                                   arg=before)
            page.locator("#pause").click()
            assert not errors, errors
            page.close()
        browser.close()


if __name__ == "__main__":
    check_preview()
    check_runtime()
    print("Display smoke passed (local Runtime, synthetic provider and native simulator).")
