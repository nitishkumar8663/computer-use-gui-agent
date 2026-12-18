"""Integration test: the CDP bridge against a REAL headless Chromium.

This is the only test file that needs a browser. It launches the
agent's OWN headless Chromium (own throwaway profile - never the
signed-in headed browser) against the local demo page served from
127.0.0.1, and drives the full loop: goto, snapshot, find, verified
coordinate click, type, visual validation, screenshot diff.

If Chromium cannot launch here, the test SKIPS with the reason - the
live-browser proof then rests on demo/demo.py, which reports the same
failure explicitly instead of claiming a run that did not happen.
"""

import functools
import http.server
import json
import threading
import unittest
from pathlib import Path

from guia.browser import CdpBridgeBrowser
from guia.click import click_element
from guia.diff import decode_png, diff_png_bytes
from guia.errors import BrowserError
from guia.runner import Runner

HERE = Path(__file__).resolve().parent
DEMO_DIR = HERE.parent / "demo"


class TestCdpBridgeLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(
            http.server.SimpleHTTPRequestHandler, directory=str(DEMO_DIR))
        cls.server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        try:
            self.browser = CdpBridgeBrowser()
            self.browser.launch()
        except BrowserError as exc:
            self.skipTest(f"headless Chromium unavailable: {exc}")

    def tearDown(self):
        self.browser.close()

    def test_full_loop_against_local_page(self):
        url = f"{self.base_url}/test_page.html"
        info = self.browser.goto(url)
        self.assertIn("test_page.html", info.get("url", ""))
        snap = self.browser.snapshot()
        self.assertTrue(snap.text_present("GUI Agent Test Page"))
        field = snap.find_one(role="textbox", name="Name")
        button = snap.find_one(role="button", text="Show details")
        before = self.browser.screenshot()
        before_img = decode_png(before)
        self.assertEqual((before_img.width, before_img.height),
                         (1280, 800))
        click_element(self.browser, field)
        self.browser.type_text("Ada Lovelace")
        snap2 = self.browser.snapshot()
        live_field = snap2.by_path(field.path)
        self.assertIsNotNone(live_field)
        self.assertEqual(live_field.value, "Ada Lovelace")
        click_element(self.browser, button)
        snap3 = self.browser.snapshot()
        self.assertTrue(snap3.text_present("Details for Ada Lovelace"))
        after = self.browser.screenshot()
        result = diff_png_bytes(before, after)
        self.assertTrue(result.changed)
        self.assertGreater(result.changed_pixels, 1000)

    def test_runner_demo_plan_live(self):
        plan = json.loads((DEMO_DIR / "plan.json").read_text())
        for step in plan:
            if step.get("url"):
                step["url"] = step["url"].replace(
                    "{BASE}", self.base_url)
        result = Runner(self.browser, run_id="live-test").run(plan)
        self.assertTrue(result.ok, result.transcript())


if __name__ == "__main__":
    unittest.main()
