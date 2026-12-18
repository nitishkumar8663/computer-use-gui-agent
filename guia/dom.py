"""DOM parsing: a page's elements as a queryable tree, from two sources.

1. A CDP snapshot (list of dicts produced by the browser bridge's
   in-page JavaScript) - full data: bounding boxes, visibility, values.
2. Raw HTML (``DomSnapshot.from_html``) - no geometry, used by the
   no-browser fallback and by tests. Rects are ``None`` there.

Finding is by role / text / name / tag, with a deterministic ranking:
exact text beats prefix beats contains; a role match beats a bare text
match; enabled beats disabled; smaller area breaks ties before document
order. Hidden elements are excluded by default.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from .errors import ElementNotFoundError

# Implicit ARIA roles for the tags a GUI agent actually clicks and types in.
IMPLICIT_ROLES = {
    "a": "link",
    "button": "button",
    "h1": "heading",
    "h2": "heading",
    "h3": "heading",
    "h4": "heading",
    "h5": "heading",
    "h6": "heading",
    "img": "img",
    "input": "textbox",  # refined by type below
    "select": "combobox",
    "textarea": "textbox",
    "ul": "list",
    "ol": "list",
    "li": "listitem",
    "table": "table",
    "form": "form",
    "nav": "navigation",
    "main": "main",
    "header": "banner",
    "footer": "contentinfo",
}

INPUT_ROLES = {
    "button": "button",
    "submit": "button",
    "reset": "button",
    "checkbox": "checkbox",
    "radio": "radio",
    "range": "slider",
    "search": "searchbox",
    "password": "textbox",
    "email": "textbox",
    "tel": "textbox",
    "url": "textbox",
    "number": "spinbutton",
    "date": "textbox",
    "hidden": None,  # never clickable; excluded from snapshots
}


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def centre(self) -> tuple[float, float]:
        """Centre coordinates - the click point. See click.py."""
        return (self.x + self.width / 2.0, self.y + self.height / 2.0)

    def moved_from(self, other: "Rect", tolerance: float = 2.0) -> bool:
        """True if any edge moved by more than ``tolerance`` px."""
        return (
            abs(self.x - other.x) > tolerance
            or abs(self.y - other.y) > tolerance
            or abs(self.width - other.width) > tolerance
            or abs(self.height - other.height) > tolerance
        )

    def as_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "width": self.width,
                "height": self.height}


@dataclass
class Element:
    """One element of a parsed page."""

    tag: str
    role: str | None
    text: str = ""
    rect: Rect | None = None
    visible: bool = True
    attrs: dict = field(default_factory=dict)
    path: str = ""  # unique CSS-ish path, e.g. body > div:nth-of-type(1) > button
    index: int = 0  # document order in the snapshot

    @property
    def name(self) -> str:
        """Accessible-ish name: aria-label, then placeholder, then id/name."""
        for key in ("aria-label", "placeholder", "id", "name"):
            value = self.attrs.get(key)
            if value:
                return value
        return ""

    @property
    def value(self) -> str:
        return self.attrs.get("value", "")

    @property
    def disabled(self) -> bool:
        # HTML boolean attribute: presence means disabled (value is
        # None for bare `disabled`, "true" from CDP snapshots).
        if "disabled" not in self.attrs:
            return False
        value = self.attrs.get("disabled")
        return value is None or str(value).lower() not in ("false", "0", "")

    def centre(self) -> tuple[float, float]:
        if self.rect is None:
            raise ValueError(f"element {self.describe()} has no bounding box")
        return self.rect.centre

    def describe(self) -> str:
        bits = [self.tag]
        if self.role:
            bits.append(f"role={self.role}")
        if self.text:
            bits.append(f"text={self.text[:60]!r}")
        if self.path:
            bits.append(f"path={self.path}")
        return "<" + " ".join(bits) + ">"


def implicit_role(tag: str, attrs: dict) -> str | None:
    tag = tag.lower()
    if tag == "input":
        return INPUT_ROLES.get(attrs.get("type", "text").lower(), "textbox")
    return IMPLICIT_ROLES.get(tag)


@dataclass
class DomSnapshot:
    """A parsed page: flat element list in document order + page meta."""

    elements: list[Element] = field(default_factory=list)
    url: str = ""
    title: str = ""

    # -- construction -------------------------------------------------
    @classmethod
    def from_cdp(cls, raw_elements: list[dict], *, url: str = "",
                 title: str = "") -> "DomSnapshot":
        """Build from the bridge's snapshot dicts (see browser.SNAPSHOT_JS)."""
        elements = []
        for i, raw in enumerate(raw_elements):
            rect_raw = raw.get("rect") or {}
            rect = None
            if rect_raw.get("width") is not None:
                rect = Rect(
                    x=float(rect_raw.get("x", 0)),
                    y=float(rect_raw.get("y", 0)),
                    width=float(rect_raw.get("width", 0)),
                    height=float(rect_raw.get("height", 0)),
                )
            elements.append(Element(
                tag=str(raw.get("tag", "")).lower(),
                role=raw.get("role"),
                text=str(raw.get("text", "") or ""),
                rect=rect,
                visible=bool(raw.get("visible", True)),
                attrs=dict(raw.get("attrs") or {}),
                path=str(raw.get("path", "") or ""),
                index=i,
            ))
        return cls(elements=elements, url=url, title=title)

    @classmethod
    def from_html(cls, html: str, *, url: str = "") -> "DomSnapshot":
        """Parse raw HTML into elements (no geometry; rects are None)."""
        parser = _HtmlElementParser()
        parser.feed(html)
        parser.close()
        return cls(elements=parser.elements, url=url,
                   title=parser.title)

    # -- querying -----------------------------------------------------
    def find(self, *, role: str | None = None, text: str | None = None,
             name: str | None = None, tag: str | None = None,
             selector_path: str | None = None,
             visible_only: bool = True) -> list[Element]:
        """All matching elements, best first. See module docstring for ranking.

        ``text`` matches exactly (case-insensitive, stripped) or as a
        substring; ``name`` matches aria-label / placeholder / id / name.
        ``selector_path`` restricts to one exact element path.
        """
        role = role.lower() if role else None
        tag = tag.lower() if tag else None
        text_norm = _norm(text) if text else None
        name_norm = _norm(name) if name else None
        scored: list[tuple[float, float, int, Element]] = []
        for el in self.elements:
            if visible_only and not el.visible:
                continue
            if selector_path is not None and el.path != selector_path:
                continue
            if role is not None and (el.role or "") != role:
                continue
            if tag is not None and el.tag != tag:
                continue
            score = 0.0
            if text_norm is not None:
                el_text = _norm(el.text)
                if el_text == text_norm:
                    score += 50
                elif el_text.startswith(text_norm):
                    score += 35
                elif text_norm in el_text:
                    score += 25
                else:
                    continue  # required text did not match at all
            if name_norm is not None:
                el_name = _norm(el.name)
                if el_name == name_norm:
                    score += 30
                elif name_norm in el_name and el_name:
                    score += 15
                else:
                    continue
            if role is not None:
                score += 20
            if name is not None:
                score += 10
            if not el.disabled:
                score += 5
            else:
                score -= 50
            area = el.rect.area if el.rect else 0.0
            scored.append((score, -area, -el.index, el))
        # Highest score first; smaller area, then earlier in document order.
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [el for _, _, _, el in scored]

    def find_one(self, **kwargs) -> Element:
        """Best match, or ElementNotFoundError with the criteria attached."""
        matches = self.find(**kwargs)
        if not matches:
            criteria = {k: v for k, v in kwargs.items() if v is not None}
            raise ElementNotFoundError(
                f"no element matches {criteria} on {self.url or 'page'} "
                f"({len(self.elements)} elements in snapshot)",
                criteria=criteria,
            )
        return matches[0]

    def by_path(self, path: str) -> Element | None:
        for el in self.elements:
            if el.path == path:
                return el
        return None

    def text_present(self, text: str) -> bool:
        needle = _norm(text)
        return any(needle in _norm(el.text) for el in self.elements
                   if el.visible)

    def describe(self, limit: int = 20) -> str:
        lines = [f"{len(self.elements)} elements @ {self.url or '(no url)'}"]
        for el in self.elements[:limit]:
            lines.append(f"  {el.describe()}")
        if len(self.elements) > limit:
            lines.append(f"  ... +{len(self.elements) - limit} more")
        return "\n".join(lines)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


class _HtmlElementParser(HTMLParser):
    """Minimal HTML -> Element list. Text is collected per element."""

    # Tags whose text content is the element's own label.
    _TEXT_TAGS = {"button", "a", "h1", "h2", "h3", "h4", "h5", "h6",
                  "p", "span", "label", "li", "td", "th", "div", "option"}
    # Void tags never have children or an end tag - never push them.
    _VOID_TAGS = {"input", "img", "br", "hr", "meta", "link", "area",
                  "base", "col", "embed", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[Element] = []
        self.title = ""
        self._stack: list[dict] = []  # open elements: {tag, attrs, text, path}
        self._in_title = False
        self._counters: dict[str, int] = {}  # sibling counts per parent path

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrs_d = dict(attrs)
        if tag == "title":
            self._in_title = True
        parent_path = self._stack[-1]["path"] if self._stack else ""
        key = parent_path + "|" + tag
        self._counters[key] = self._counters.get(key, 0) + 1
        path = (f"{parent_path} > {tag}:nth-of-type({self._counters[key]})"
                if parent_path else tag)
        role = attrs_d.get("role") or implicit_role(tag, attrs_d)
        if tag == "input" and role is None:
            return  # hidden inputs etc. are not GUI elements
        style = (attrs_d.get("style") or "").replace(" ", "").lower()
        visible = ("display:none" not in style
                   and "visibility:hidden" not in style)
        el = Element(
            tag=tag,
            role=role,
            text="",
            rect=None,
            visible=visible,
            attrs={k: v for k, v in attrs_d.items() if k != "role"},
            path=path,
            index=len(self.elements),
        )
        # value for inputs/selects is an attribute, not text
        if tag in ("input", "select", "textarea"):
            el.attrs.setdefault("value", attrs_d.get("value", ""))
        self.elements.append(el)
        if tag not in self._VOID_TAGS:
            self._stack.append({"tag": tag, "attrs": attrs_d, "text": "",
                                "path": path, "el": el})

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        # Pop from the top down to the matching open element, flushing
        # each popped frame's text into its own element (tolerates
        # unclosed tags instead of leaving them on the stack).
        popped = []
        while self._stack:
            frame = self._stack.pop()
            popped.append(frame)
            if frame["tag"] in self._TEXT_TAGS:
                # Whitespace-collapse, but preserve case: matching
                # normalises case itself; stored text must stay faithful.
                frame["el"].text = re.sub(
                    r"\s+", " ", frame["text"]).strip()[:200]
            if frame["tag"] == tag:
                break
        # Propagate the matched frame's text to its parent container.
        if (popped and popped[-1]["tag"] == tag and self._stack
                and popped[-1]["text"].strip()):
            self._stack[-1]["text"] += " " + popped[-1]["text"]

    def handle_data(self, data):
        if self._in_title:
            self.title += data.strip()
            return
        if self._stack:
            self._stack[-1]["text"] += data

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)
