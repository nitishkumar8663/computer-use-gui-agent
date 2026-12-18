"""Tests: coordinate clicking and stale-element detection."""

import unittest

from guia.click import _is_descendant_or_self, centre_of, click_element, \
    verify_click_target
from guia.dom import Rect
from guia.errors import ElementNotFoundError, StaleElementError
from fake_browser import FakeBrowser


class TestCentre(unittest.TestCase):
    def test_centre_of_rect(self):
        self.assertEqual(centre_of(Rect(10, 20, 100, 40)), (60.0, 40.0))


class TestDescendantCheck(unittest.TestCase):
    def test_self_and_descendant(self):
        self.assertTrue(_is_descendant_or_self(
            "body > button:nth-of-type(1)", "body > button:nth-of-type(1)"))
        self.assertTrue(_is_descendant_or_self(
            "body > button:nth-of-type(1) > span:nth-of-type(1)",
            "body > button:nth-of-type(1)"))

    def test_sibling_and_parent_are_not_ok(self):
        self.assertFalse(_is_descendant_or_self(
            "body > button:nth-of-type(2)", "body > button:nth-of-type(1)"))
        self.assertFalse(_is_descendant_or_self(
            "body", "body > button:nth-of-type(1)"))
        self.assertFalse(_is_descendant_or_self("", "body"))


class TestVerifyClickTarget(unittest.TestCase):
    def setUp(self):
        self.browser = FakeBrowser()

    def _button(self):
        return self.browser.snapshot().find_one(
            role="button", text="Show details")

    def test_happy_path_returns_centre(self):
        plan = verify_click_target(self.browser, self._button())
        self.assertEqual((plan.x, plan.y), (120.0, 225.0))
        self.assertTrue(any("elementFromPoint ok" in c
                            for c in plan.checks))

    def test_click_element_sends_real_mouse_click(self):
        plan = click_element(self.browser, self._button())
        self.assertEqual(self.browser.clicks, [(plan.x, plan.y)])
        # The fake page reacted: the panel is now visible.
        snap = self.browser.snapshot()
        self.assertTrue(snap.text_present("Details for stranger"))

    def test_moved_element_is_stale(self):
        button = self._button()
        self.browser.move_element(button.path, 30, 0)
        with self.assertRaises(StaleElementError) as ctx:
            verify_click_target(self.browser, button)
        self.assertIn("moved", str(ctx.exception))
        self.assertEqual(self.browser.clicks, [])  # no click was sent

    def test_vanished_element_raises(self):
        button = self._button()
        self.browser.remove_element(button.path)
        with self.assertRaises(ElementNotFoundError):
            verify_click_target(self.browser, button)
        self.assertEqual(self.browser.clicks, [])

    def test_covering_element_refuses_click(self):
        button = self._button()
        # A modal/toast now covers the button's centre.
        self.browser.add_overlay(Rect(100, 210, 60, 30), text="toast")
        with self.assertRaises(StaleElementError) as ctx:
            verify_click_target(self.browser, button)
        self.assertIn("wrong element under the cursor",
                      str(ctx.exception))
        self.assertEqual(self.browser.clicks, [])

    def test_element_without_rect_is_stale(self):
        from guia.dom import DomSnapshot
        snap = DomSnapshot.from_html(
            '<button>Show details</button>')
        button = snap.find_one(role="button", text="Show details")
        with self.assertRaises(StaleElementError):
            verify_click_target(self.browser, button)


if __name__ == "__main__":
    unittest.main()
