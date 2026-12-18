"""Tests: DOM parsing and ranked finding."""

import unittest

from guia.dom import DomSnapshot, Rect
from guia.errors import ElementNotFoundError

SAMPLE_HTML = """
<html><head><title>Test</title></head><body>
<h1>GUI Agent Test Page</h1>
<input id="name" name="name" type="text" placeholder="Type your name"
       aria-label="Name" value="">
<input id="secret" type="hidden" value="nope">
<button id="show-btn">Show details</button>
<button id="show-btn-2" disabled>Show details panel</button>
<button id="reset-btn">Reset</button>
<a href="/help">Help centre</a>
<div id="details" style="display: none" role="region">Details panel</div>
</body></html>
"""


class TestFromHtml(unittest.TestCase):
    def setUp(self):
        self.snap = DomSnapshot.from_html(SAMPLE_HTML, url="http://x/test")

    def test_title_and_url(self):
        self.assertEqual(self.snap.title, "Test")
        self.assertEqual(self.snap.url, "http://x/test")

    def test_hidden_input_excluded(self):
        self.assertFalse(any(el.attrs.get("id") == "secret"
                             for el in self.snap.elements))

    def test_implicit_roles(self):
        btn = self.snap.find_one(tag="button", text="Reset")
        self.assertEqual(btn.role, "button")
        link = self.snap.find_one(tag="a")
        self.assertEqual(link.role, "link")
        heading = self.snap.find_one(tag="h1")
        self.assertEqual(heading.role, "heading")
        field = self.snap.find_one(tag="input")
        self.assertEqual(field.role, "textbox")

    def test_name_from_aria_label_then_placeholder(self):
        field = self.snap.find_one(tag="input")
        self.assertEqual(field.name, "Name")  # aria-label wins

    def test_no_geometry_from_html(self):
        btn = self.snap.find_one(text="Reset")
        self.assertIsNone(btn.rect)

    def test_find_by_role(self):
        buttons = self.snap.find(role="button")
        self.assertEqual(len(buttons), 3)
        self.assertEqual(buttons[0].text, "Show details")

    def test_exact_text_beats_contains(self):
        # "Show details" is exact for btn 1, a prefix for btn 2.
        matches = self.snap.find(text="Show details")
        self.assertEqual(matches[0].attrs["id"], "show-btn")
        self.assertEqual(matches[1].attrs["id"], "show-btn-2")

    def test_enabled_beats_disabled(self):
        matches = self.snap.find(text="Show details")
        self.assertFalse(matches[0].disabled)
        self.assertTrue(matches[1].disabled)

    def test_find_by_name(self):
        field = self.snap.find_one(name="Name")
        self.assertEqual(field.attrs["id"], "name")

    def test_hidden_div_excluded_by_default(self):
        self.assertEqual(self.snap.find(role="region"), [])
        found = self.snap.find(role="region", visible_only=False)
        self.assertEqual(len(found), 1)

    def test_find_one_missing_raises_with_criteria(self):
        with self.assertRaises(ElementNotFoundError) as ctx:
            self.snap.find_one(role="button", text="Nope")
        self.assertEqual(ctx.exception.criteria["text"], "Nope")

    def test_text_present(self):
        self.assertTrue(self.snap.text_present("help centre"))
        self.assertFalse(self.snap.text_present("banana"))


class TestFromCdp(unittest.TestCase):
    def test_rects_and_centre(self):
        snap = DomSnapshot.from_cdp([
            {"tag": "button", "role": "button", "text": "Go",
             "rect": {"x": 10, "y": 20, "width": 100, "height": 40},
             "visible": True, "attrs": {"id": "go"},
             "path": "body > button:nth-of-type(1)"},
        ], url="http://x/")
        el = snap.find_one(role="button", text="Go")
        self.assertEqual(el.centre(), (60.0, 40.0))
        self.assertEqual(el.rect.area, 4000)


class TestRect(unittest.TestCase):
    def test_moved_from_tolerance(self):
        r = Rect(10, 20, 100, 40)
        self.assertFalse(r.moved_from(Rect(11, 21, 100, 40), tolerance=2.0))
        self.assertTrue(r.moved_from(Rect(13, 20, 100, 40), tolerance=2.0))
        self.assertTrue(r.moved_from(Rect(10, 20, 103, 40), tolerance=2.0))


if __name__ == "__main__":
    unittest.main()
