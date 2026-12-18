"""Tests: visual element validation."""

import unittest

from guia.dom import DomSnapshot
from guia.errors import VerificationError
from guia.validate import (
    expect_absent,
    expect_element,
    expect_text,
    expect_value,
)
from fake_browser import FakeBrowser


class TestValidate(unittest.TestCase):
    def setUp(self):
        self.browser = FakeBrowser()
        self.snap = self.browser.snapshot()

    def test_expect_element_found(self):
        el = expect_element(self.snap, role="button", text="Show details")
        self.assertEqual(el.text, "Show details")

    def test_expect_element_missing_raises_with_evidence(self):
        with self.assertRaises(VerificationError) as ctx:
            expect_element(self.snap, role="button", text="No such button")
        self.assertIn("elements", ctx.exception.evidence)
        self.assertIn("snapshot_excerpt", ctx.exception.evidence)

    def test_expect_text(self):
        self.assertTrue(expect_text(self.snap, "GUI Agent Test Page"))
        with self.assertRaises(VerificationError):
            expect_text(self.snap, "banana")

    def test_expect_absent(self):
        # Details panel is hidden: not present in the visible snapshot.
        self.assertIsNone(expect_absent(
            self.snap, role="region", text="Details for"))
        with self.assertRaises(VerificationError):
            expect_absent(self.snap, role="button", text="Show details")

    def test_expect_value(self):
        field = self.snap.find_one(role="textbox", name="Name")
        self.assertTrue(expect_value(self.snap, field.path, ""))
        with self.assertRaises(VerificationError) as ctx:
            expect_value(self.snap, field.path, "Ada")
        self.assertIn("typing did not land", str(ctx.exception))

    def test_expect_value_missing_element(self):
        with self.assertRaises(VerificationError):
            expect_value(self.snap, "body > nope", "x")

    def test_hidden_panel_not_found_until_shown(self):
        self.assertEqual(self.snap.find(role="region"), [])
        # Click "Show details" via the fake, then it validates.
        button = self.snap.find_one(role="button", text="Show details")
        from guia.click import click_element
        click_element(self.browser, button)
        snap2 = self.browser.snapshot()
        el = expect_element(snap2, role="region", text="Details for")
        self.assertIn("Details for stranger", el.text)


if __name__ == "__main__":
    unittest.main()
