"""Visual element validation - after each action, prove the page is in
the expected state, on the page, not in our head.

A click is not "done" when the mouse event was sent. It is done when
the expected element or state is *present in a fresh snapshot*.
Every check re-reads the DOM from the browser and, on failure, raises
:class:`VerificationError` carrying the evidence (what was expected,
what the page actually showed, a snapshot excerpt) so a human can see
exactly what went wrong. The runner stops the run on the first failed
verification - it never claims success past a failed check.
"""

from __future__ import annotations

from .dom import DomSnapshot
from .errors import VerificationError


def _evidence(snapshot: DomSnapshot, **extra) -> dict:
    evidence = {
        "url": snapshot.url,
        "elements": len(snapshot.elements),
        "snapshot_excerpt": snapshot.describe(limit=15),
    }
    evidence.update(extra)
    return evidence


def expect_element(snapshot: DomSnapshot, *, role: str | None = None,
                   text: str | None = None, name: str | None = None,
                   tag: str | None = None, visible_only: bool = True,
                   what: str = "expected element"):
    """Assert a matching element is present; return the best match."""
    matches = snapshot.find(role=role, text=text, name=name, tag=tag,
                            visible_only=visible_only)
    if not matches:
        criteria = {k: v for k, v in
                    {"role": role, "text": text, "name": name,
                     "tag": tag}.items() if v is not None}
        raise VerificationError(
            f"{what}: no element matches {criteria}",
            evidence=_evidence(snapshot, criteria=criteria))
    return matches[0]


def expect_absent(snapshot: DomSnapshot, *, role: str | None = None,
                  text: str | None = None, name: str | None = None,
                  tag: str | None = None, what: str = "element"):
    """Assert no matching element is present (e.g. a dialog closed)."""
    matches = snapshot.find(role=role, text=text, name=name, tag=tag)
    if matches:
        criteria = {k: v for k, v in
                    {"role": role, "text": text, "name": name,
                     "tag": tag}.items() if v is not None}
        raise VerificationError(
            f"{what}: element should be gone but is still present: "
            f"{matches[0].describe()}",
            evidence=_evidence(snapshot, criteria=criteria,
                               found=matches[0].describe()))
    return None


def expect_text(snapshot: DomSnapshot, text: str, *,
                what: str = "expected text"):
    """Assert ``text`` appears anywhere in the visible page text."""
    if not snapshot.text_present(text):
        raise VerificationError(
            f"{what}: text {text!r} not found on the page",
            evidence=_evidence(snapshot, text=text))
    return True


def expect_value(snapshot: DomSnapshot, element_path: str, value: str,
                 *, what: str = "expected value"):
    """Assert an input's current value equals ``value`` (typing landed)."""
    el = snapshot.by_path(element_path)
    if el is None:
        raise VerificationError(
            f"{what}: element {element_path} not found for value check",
            evidence=_evidence(snapshot, path=element_path))
    if el.value != value:
        raise VerificationError(
            f"{what}: input {element_path} has value {el.value!r}, "
            f"expected {value!r} - typing did not land",
            evidence=_evidence(snapshot, path=element_path,
                               actual=el.value, expected=value))
    return True
