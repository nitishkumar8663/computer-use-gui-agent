"""Errors for the GUI agent. Every failure carries evidence where it can."""

from __future__ import annotations


class GuiaError(Exception):
    """Base error for the GUI agent."""


class BrowserError(GuiaError):
    """The browser / CDP bridge failed (launch, navigation, bridge crash)."""


class ElementNotFoundError(GuiaError):
    """No element matched the find criteria."""

    def __init__(self, message: str, *, criteria: dict | None = None,
                 candidates: list | None = None):
        super().__init__(message)
        self.criteria = criteria or {}
        self.candidates = candidates or []


class StaleElementError(GuiaError):
    """The element moved, vanished, or is no longer under its coordinates.

    Raised *before* a click is sent, so a click never lands on the wrong
    control. Carries the expected vs observed coordinates/element.
    """

    def __init__(self, message: str, *, expected: dict | None = None,
                 observed: dict | None = None):
        super().__init__(message)
        self.expected = expected or {}
        self.observed = observed or {}


class VerificationError(GuiaError):
    """A post-action visual/state check failed. The run stops here."""

    def __init__(self, message: str, *, evidence: dict | None = None):
        super().__init__(message)
        self.evidence = evidence or {}


class PlanError(GuiaError):
    """The plan itself is malformed (unknown action, missing field)."""


class DiffError(GuiaError):
    """Screenshot diffing failed (unreadable PNG, mismatched sizes)."""
