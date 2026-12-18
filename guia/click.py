"""Coordinate clicking - with a pre-click verification that the element
is still at those coordinates.

Hard-won lesson, encoded here (from the Spark's X automation): never
trust ``el.click()``. On X, ``el.click()`` on a ``[role="menuitem"]``
silently did nothing - no dialog, no action. Only a real mouse click
at the element's bounding-box centre (CDP ``Input.dispatchMouseEvent``,
via Puppeteer's ``page.mouse.click``) opened the dialog. So this agent
clicks *only* with real mouse input, at the centre of the bounding box,
and only after re-verifying, immediately before the click:

1. Re-query the element by its path: if it is gone, it is stale.
2. Compare its current rect with the snapshot rect: moved > 2px, stale.
3. ``elementFromPoint`` at the centre: the element under the cursor
   must be the target or one of its descendants (a click on a child
   span still lands on the button). Anything else - a modal, a toast,
   a shifted layout - means the click would land on the wrong control,
   so refuse.

The browser interface used here is the ``Browser`` protocol in
browser.py; tests drive it with a fake, the demo with the real bridge.
"""

from __future__ import annotations

from dataclasses import dataclass

from .dom import Element, Rect
from .errors import ElementNotFoundError, StaleElementError

# Pixels an element may drift between snapshot and click before we
# refuse. Covers sub-pixel rounding, not layout shifts.
MOVE_TOLERANCE_PX = 2.0


@dataclass(frozen=True)
class ClickPlan:
    """A verified, ready-to-send click: coordinates + what was checked."""

    x: float
    y: float
    element: Element
    checks: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "x": round(self.x, 1),
            "y": round(self.y, 1),
            "element": self.element.describe(),
            "checks": list(self.checks),
        }


def centre_of(rect: Rect) -> tuple[float, float]:
    """Click point for a bounding box: its centre."""
    return rect.centre


def _is_descendant_or_self(probe_path: str, target_path: str) -> bool:
    """Is the probed element the target, or inside it?

    Paths are ``parent > child`` chains; a descendant's path starts
    with the target's path plus the separator.
    """
    if not probe_path or not target_path:
        return False
    return (probe_path == target_path
            or probe_path.startswith(target_path + " > "))


def verify_click_target(browser, element: Element,
                        *, tolerance: float = MOVE_TOLERANCE_PX) -> ClickPlan:
    """Re-verify ``element`` against the live page and return a ClickPlan.

    ``browser`` needs ``requery(path)`` (current rect or None) and
    ``probe(x, y)`` (element at a point, or None). Raises
    :class:`StaleElementError` / :class:`ElementNotFoundError` - never
    returns a plan for a target that is not where we think it is.
    """
    if element.rect is None:
        raise StaleElementError(
            f"cannot click {element.describe()}: no bounding box "
            "(element came from raw HTML, not a live snapshot)")
    if not element.path:
        raise StaleElementError(
            f"cannot click {element.describe()}: no element path to re-query")
    checks: list[str] = []
    current = browser.requery(element.path)
    if current is None:
        raise ElementNotFoundError(
            f"element vanished before click: {element.describe()}",
            criteria={"path": element.path})
    if current.moved_from(element.rect, tolerance=tolerance):
        raise StaleElementError(
            f"element moved before click: {element.describe()} "
            f"(was {element.rect.as_dict()}, now {current.as_dict()})",
            expected=element.rect.as_dict(),
            observed=current.as_dict())
    checks.append(f"rect stable {current.as_dict()}")
    x, y = centre_of(current)
    probed = browser.probe(x, y)
    if probed is None:
        raise StaleElementError(
            f"nothing under the cursor at ({x:.1f}, {y:.1f}) for "
            f"{element.describe()} - page may have scrolled away",
            expected={"x": x, "y": y, "path": element.path},
            observed={})
    if not _is_descendant_or_self(probed.get("path", ""), element.path):
        raise StaleElementError(
            f"wrong element under the cursor at ({x:.1f}, {y:.1f}): "
            f"expected {element.describe()}, found "
            f"{probed.get('tag')} {probed.get('path')!r} "
            f"text={probed.get('text', '')[:60]!r} - refusing the click",
            expected={"x": x, "y": y, "path": element.path},
            observed=probed)
    checks.append(
        f"elementFromPoint ok: {probed.get('tag')} {probed.get('path')!r}")
    return ClickPlan(x=x, y=y, element=element, checks=tuple(checks))


def click_element(browser, element: Element, **kwargs) -> ClickPlan:
    """Verify, then send one real mouse click at the element's centre.

    Returns the ClickPlan that was executed. The click itself goes
    through ``browser.mouse_click`` - real mouse input, never
    ``el.click()``.
    """
    plan = verify_click_target(browser, element, **kwargs)
    browser.mouse_click(plan.x, plan.y)
    return plan
