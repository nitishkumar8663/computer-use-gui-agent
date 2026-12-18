"""Computer-use GUI agent - automate the software that has no API.

DOM parsing, coordinate clicking with real mouse input, screenshot
diffing, and visual element validation, driven by a small verified
plan language. Stdlib-only Python; the only non-Python part is a thin
Node CDP bridge (``cdp_bridge.js``) that owns the Puppeteer connection
and does no deciding of its own.
"""

from .browser import Browser, CdpBridgeBrowser
from .click import ClickPlan, click_element, verify_click_target
from .diff import DiffResult, ImageData, average_hash, decode_png, \
    diff_images, diff_png_bytes, encode_png, hamming
from .dom import DomSnapshot, Element, Rect
from .errors import (
    BrowserError,
    DiffError,
    ElementNotFoundError,
    GuiaError,
    PlanError,
    StaleElementError,
    VerificationError,
)
from .runner import RunResult, Runner, StepRecord
from .validate import expect_absent, expect_element, expect_text, \
    expect_value

__version__ = "0.1.0"

__all__ = [
    "Browser",
    "BrowserError",
    "CdpBridgeBrowser",
    "ClickPlan",
    "DiffError",
    "DiffResult",
    "DomSnapshot",
    "Element",
    "ElementNotFoundError",
    "GuiaError",
    "ImageData",
    "PlanError",
    "Rect",
    "RunResult",
    "Runner",
    "StaleElementError",
    "StepRecord",
    "VerificationError",
    "average_hash",
    "click_element",
    "decode_png",
    "diff_images",
    "diff_png_bytes",
    "encode_png",
    "expect_absent",
    "expect_element",
    "expect_text",
    "expect_value",
    "hamming",
    "verify_click_target",
]
