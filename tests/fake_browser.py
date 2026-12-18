"""Fake browser for unit tests: implements the guia Browser interface
over an in-memory model of demo/test_page.html.

State it models: the name field's value, whether the details panel is
visible, and the status line text. Clicking "Show details" reveals the
panel with "Details for <name>"; "Reset" hides it again. Screenshots
are small PNGs whose pixels depend on the state, so screenshot diffing
sees a real change after the click.
"""

from __future__ import annotations

from guia.browser import Browser
from guia.diff import encode_png
from guia.dom import DomSnapshot, Element, Rect


def _base_elements():
    return [
        {"tag": "h1", "role": "heading", "text": "GUI Agent Test Page",
         "rect": Rect(40, 40, 400, 40), "visible": True, "attrs": {},
         "path": "body > h1:nth-of-type(1)"},
        {"tag": "input", "role": "textbox", "text": "",
         "rect": Rect(40, 120, 320, 40), "visible": True,
         "attrs": {"id": "name", "name": "name", "type": "text",
                   "placeholder": "Type your name", "aria-label": "Name",
                   "value": ""},
         "path": "body > input:nth-of-type(1)", "on_click": "focus"},
        {"tag": "button", "role": "button", "text": "Show details",
         "rect": Rect(40, 200, 160, 50), "visible": True,
         "attrs": {"id": "show-btn"}, "path": "body > button:nth-of-type(1)",
         "on_click": "show"},
        {"tag": "button", "role": "button", "text": "Reset",
         "rect": Rect(210, 200, 120, 50), "visible": True,
         "attrs": {"id": "reset-btn"}, "path": "body > button:nth-of-type(2)",
         "on_click": "reset"},
        {"tag": "p", "role": None, "text": "Details hidden.",
         "rect": Rect(40, 270, 300, 30), "visible": True, "attrs": {},
         "path": "body > p:nth-of-type(1)"},
        {"tag": "div", "role": "region", "text": "",
         "rect": Rect(40, 320, 600, 80), "visible": False,
         "attrs": {"id": "details", "aria-label": "Details panel"},
         "path": "body > div:nth-of-type(1)", "on_click": None},
    ]


class FakeBrowser(Browser):
    """In-memory stand-in for CdpBridgeBrowser."""

    def __init__(self, url: str = "http://127.0.0.1:1/test_page.html"):
        self.url = url
        self._model = _base_elements()
        self._name = ""
        self._details_visible = False
        self._status = "Details hidden."
        self._focused: str | None = None
        self.clicks: list[tuple[float, float]] = []
        self.typed: list[str] = []
        self.closed = False

    # -- test hooks ---------------------------------------------------
    def move_element(self, path: str, dx: float, dy: float) -> None:
        for el in self._model:
            if el["path"] == path:
                r = el["rect"]
                el["rect"] = Rect(r.x + dx, r.y + dy, r.width, r.height)

    def remove_element(self, path: str) -> None:
        self._model = [el for el in self._model if el["path"] != path]

    def add_overlay(self, rect: Rect, text: str = "overlay") -> None:
        """A covering element on top (later in DOM = hit by probe)."""
        self._model.append({
            "tag": "div", "role": None, "text": text, "rect": rect,
            "visible": True, "attrs": {},
            "path": "body > div:nth-of-type(2)", "on_click": None})

    # -- Browser interface --------------------------------------------
    def goto(self, url: str, *, timeout: float = 30.0) -> dict:
        self.url = url
        return {"url": url, "title": "GUI Agent Test Page"}

    def snapshot(self) -> DomSnapshot:
        elements = []
        for i, raw in enumerate(self._model):
            attrs = dict(raw["attrs"])
            text = raw["text"]
            visible = raw["visible"]
            rect = raw["rect"]
            if raw["path"] == "body > input:nth-of-type(1)":
                attrs["value"] = self._name
            if raw["path"] == "body > p:nth-of-type(1)":
                text = self._status
            if raw["path"] == "body > div:nth-of-type(1)":
                visible = self._details_visible
                text = f"Details for {self._name or 'stranger'}" \
                    if self._details_visible else ""
            elements.append(Element(
                tag=raw["tag"], role=raw["role"], text=text,
                rect=rect if visible else Rect(0, 0, 0, 0),
                visible=visible, attrs=attrs, path=raw["path"], index=i))
        return DomSnapshot(elements=elements, url=self.url,
                           title="GUI Agent Test Page")

    def query(self, selector: str) -> list[Element]:
        found = []
        for el in self.snapshot().elements:
            if selector.startswith("#"):
                if el.attrs.get("id") == selector[1:]:
                    found.append(el)
            elif el.tag == selector:
                found.append(el)
        return found

    def screenshot(self) -> bytes:
        w, h = 64, 40
        rgb = bytearray([255, 255, 255] * w * h)
        if self._details_visible:
            for y in range(20, 40):
                for x in range(w):
                    i = (y * w + x) * 3
                    rgb[i:i + 3] = bytes((26, 115, 232))
        if self._name:
            bar = min(len(self._name), 32)
            for y in range(0, 4):
                for x in range(bar):
                    i = (y * w + x) * 3
                    rgb[i:i + 3] = bytes((17, 17, 17))
        return encode_png(w, h, bytes(rgb))

    def mouse_click(self, x: float, y: float) -> None:
        self.clicks.append((x, y))
        target = self._element_at(x, y)
        if target is None:
            return
        action = target.get("on_click")
        if action == "focus":
            self._focused = target["path"]
        elif action == "show":
            self._details_visible = True
            self._status = "Details visible."
        elif action == "reset":
            self._details_visible = False
            self._status = "Details hidden."

    def type_text(self, text: str) -> None:
        self.typed.append(text)
        if self._focused == "body > input:nth-of-type(1)":
            self._name += text

    def requery(self, path: str) -> Rect | None:
        for el in self._model:
            if el["path"] == path:
                if path == "body > div:nth-of-type(1)" \
                        and not self._details_visible:
                    return Rect(0, 0, 0, 0)
                return el["rect"]
        return None

    def probe(self, x: float, y: float) -> dict | None:
        el = self._element_at(x, y)
        if el is None:
            return None
        return {"tag": el["tag"], "text": self._live_text(el),
                "path": el["path"]}

    def close(self) -> None:
        self.closed = True

    # -- helpers ------------------------------------------------------
    def _live_text(self, raw: dict) -> str:
        if raw["path"] == "body > p:nth-of-type(1)":
            return self._status
        if raw["path"] == "body > div:nth-of-type(1)":
            return f"Details for {self._name or 'stranger'}" \
                if self._details_visible else ""
        return raw["text"]

    def _element_at(self, x: float, y: float) -> dict | None:
        hit = None
        for raw in self._model:
            if raw["path"] == "body > div:nth-of-type(1)" \
                    and not self._details_visible:
                continue
            if not raw["visible"]:
                continue
            r = raw["rect"]
            if r.x <= x < r.x + r.width and r.y <= y < r.y + r.height:
                hit = raw  # later in DOM wins (on top)
        return hit
