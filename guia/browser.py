"""Browser access: a small interface plus the CDP bridge client.

The agent's core logic (dom / click / validate / runner) only ever talks
to the :class:`Browser` interface below. The real implementation,
:class:`CdpBridgeBrowser`, spawns a *thin* Node bridge
(``cdp_bridge.js``) that owns the Puppeteer connection. The bridge is
transport only - it evaluates JavaScript the agent hands it, sends real
mouse/keyboard input, and takes screenshots. It makes no decisions.

Lessons from the Spark's existing Puppeteer scripts, encoded here:

- **One browser job at a time, and never the signed-in one.** The
  bridge launches its *own* headless Chromium with its *own* throwaway
  profile directory (``user_data_dir``). It never connects to the
  headed Chromium on CDP port 9222 and never touches the signed-in
  X/Medium sessions.
- **Verify on the page, never trust a running script.** Every method
  returns what the page actually reported; the agent re-reads the DOM
  after every action.
- **Real mouse input.** Clicks go through ``page.mouse.click`` (CDP
  ``Input.dispatchMouseEvent``), never ``el.click()``.
"""

from __future__ import annotations

import base64
import itertools
import json
import os
import shutil
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from pathlib import Path

from .dom import DomSnapshot, Element, Rect
from .errors import BrowserError

# In-page JavaScript. The bridge ships these verbatim into
# ``page.evaluate`` (compiled there, where ``document`` exists) and
# returns the JSON result. Kept here, in Python, so the bridge stays
# transport-only.

SNAPSHOT_JS = r"""
(() => {
  const IMPLICIT = {a:'link', button:'button', h1:'heading', h2:'heading',
    h3:'heading', h4:'heading', h5:'heading', h6:'heading', img:'img',
    select:'combobox', textarea:'textbox', ul:'list', ol:'list',
    li:'listitem', table:'table', form:'form', nav:'navigation',
    main:'main', header:'banner', footer:'contentinfo'};
  const INPUT_ROLES = {button:'button', submit:'button', reset:'button',
    checkbox:'checkbox', radio:'radio', range:'slider', search:'searchbox',
    password:'textbox', email:'textbox', tel:'textbox', url:'textbox',
    number:'spinbutton', date:'textbox'};
  function pathOf(el) {
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node.tagName !== 'HTML') {
      let name = node.tagName.toLowerCase();
      let sib = node, n = 1;
      while ((sib = sib.previousElementSibling)) {
        if (sib.tagName === node.tagName) n++;
      }
      parts.unshift(name + ':nth-of-type(' + n + ')');
      node = node.parentElement;
    }
    return parts.join(' > ');
  }
  const out = [];
  const els = document.querySelectorAll('body *');
  for (const el of els) {
    const tag = el.tagName.toLowerCase();
    if (tag === 'script' || tag === 'style') continue;
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'input' && type === 'hidden') continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const visible = r.width > 0 && r.height > 0
      && cs.display !== 'none' && cs.visibility !== 'hidden'
      && parseFloat(cs.opacity) > 0;
    let role = el.getAttribute('role');
    if (!role) {
      if (tag === 'input') role = INPUT_ROLES[type] || 'textbox';
      else role = IMPLICIT[tag] || null;
    }
    const attrs = {};
    for (const k of ['id', 'name', 'type', 'placeholder', 'aria-label',
                     'href', 'value', 'checked']) {
      const v = el.getAttribute(k);
      if (v !== null && v !== undefined) attrs[k] = v;
    }
    if (el.disabled) attrs.disabled = 'true';
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      attrs.value = el.value;
    }
    out.push({tag, role, text: (el.innerText || '').trim().slice(0, 200),
      rect: {x: r.x, y: r.y, width: r.width, height: r.height},
      visible, attrs, path: pathOf(el)});
    if (out.length >= 5000) break;
  }
  return {url: location.href, title: document.title, elements: out};
})()
"""

QUERY_JS = r"""
((selector) => {
  const out = [];
  for (const el of document.querySelectorAll(selector)) {
    const r = el.getBoundingClientRect();
    out.push({tag: el.tagName.toLowerCase(),
      text: (el.innerText || '').trim().slice(0, 200),
      rect: {x: r.x, y: r.y, width: r.width, height: r.height},
      path: (() => { const parts = []; let n = el;
        while (n && n.nodeType === 1 && n.tagName !== 'HTML') {
          let name = n.tagName.toLowerCase(); let s = n, c = 1;
          while ((s = s.previousElementSibling)) {
            if (s.tagName === n.tagName) c++; }
          parts.unshift(name + ':nth-of-type(' + c + ')');
          n = n.parentElement; }
        return parts.join(' > '); })()});
  }
  return out;
})
"""

REQUERY_JS = r"""
((path) => {
  // Resolve a snapshot path back to a live element, segment by segment.
  // Snapshot paths start at <body> ("body:nth-of-type(1) > ..."), so
  // drop that leading segment and walk from document.body.
  const segs = path.split(' > ');
  if (segs.length && /^body:nth-of-type\(\d+\)$/.test(segs[0])) segs.shift();
  let node = document.body;
  for (const seg of segs) {
    const m = seg.match(/^([a-z0-9]+):nth-of-type\((\d+)\)$/);
    if (!m) return null;
    const kids = [...node.children].filter(
      c => c.tagName.toLowerCase() === m[1]);
    node = kids[parseInt(m[2], 10) - 1];
    if (!node) return null;
  }
  const r = node.getBoundingClientRect();
  return {x: r.x, y: r.y, width: r.width, height: r.height};
})
"""

PROBE_JS = r"""
((x, y) => {
  const el = document.elementFromPoint(x, y);
  if (!el) return null;
  const parts = [];
  let node = el;
  while (node && node.nodeType === 1 && node.tagName !== 'HTML') {
    let name = node.tagName.toLowerCase(); let s = node, c = 1;
    while ((s = s.previousElementSibling)) {
      if (s.tagName === node.tagName) c++; }
    parts.unshift(name + ':nth-of-type(' + c + ')');
    node = node.parentElement;
  }
  return {tag: el.tagName.toLowerCase(),
    text: (el.innerText || '').trim().slice(0, 200),
    path: parts.join(' > ')};
})
"""


class Browser(ABC):
    """The interface the agent drives. Fake it in tests; bridge it live."""

    @abstractmethod
    def goto(self, url: str, *, timeout: float = 30.0) -> dict:
        """Navigate; return ``{"url": ..., "title": ...}``."""

    @abstractmethod
    def snapshot(self) -> DomSnapshot:
        """Fresh DOM snapshot of the current page."""

    @abstractmethod
    def query(self, selector: str) -> list[Element]:
        """Elements matching a CSS selector (geometry included)."""

    @abstractmethod
    def screenshot(self) -> bytes:
        """Viewport screenshot as PNG bytes."""

    @abstractmethod
    def mouse_click(self, x: float, y: float) -> None:
        """Real mouse click at viewport coordinates."""

    @abstractmethod
    def type_text(self, text: str) -> None:
        """Type into the currently focused element."""

    @abstractmethod
    def requery(self, path: str) -> Rect | None:
        """Current bounding box of the element at ``path``, or None."""

    @abstractmethod
    def probe(self, x: float, y: float) -> dict | None:
        """Element under viewport point (``elementFromPoint``), or None."""

    @abstractmethod
    def close(self) -> None:
        """Shut the browser down."""


class CdpBridgeBrowser(Browser):
    """A Browser backed by the Node CDP bridge over stdin/stdout NDJSON.

    Launches its own headless Chromium (never the signed-in headed one)
    with a throwaway profile under ``user_data_dir`` (a temp dir by
    default, deleted on :meth:`close`).
    """

    def __init__(self, *, bridge_js: str | Path | None = None,
                 chrome_path: str | None = None,
                 user_data_dir: str | Path | None = None,
                 width: int = 1280, height: int = 800,
                 node_env: dict | None = None):
        self._bridge_js = Path(bridge_js or Path(__file__).with_name(
            "cdp_bridge.js"))
        if not self._bridge_js.exists():
            raise BrowserError(f"CDP bridge not found: {self._bridge_js}")
        self._chrome_path = chrome_path or os.environ.get("GUIA_CHROME_PATH") \
            or shutil.which("chromium-browser") or shutil.which("chromium") \
            or "/usr/bin/chromium-browser"
        self._own_profile = user_data_dir is None
        self._user_data_dir = Path(user_data_dir or tempfile.mkdtemp(
            prefix="guia-chrome-"))
        self._width = width
        self._height = height
        self._proc: subprocess.Popen | None = None
        self._ids = itertools.count(1)
        self._env = dict(os.environ)
        if node_env:
            self._env.update(node_env)
        self._closed = False

    # -- lifecycle ----------------------------------------------------
    def __enter__(self) -> "CdpBridgeBrowser":
        self.launch()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def launch(self) -> None:
        if self._proc is not None:
            return
        try:
            self._proc = subprocess.Popen(
                ["node", str(self._bridge_js)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, bufsize=1,
                env=self._env)
        except OSError as exc:
            raise BrowserError(f"could not start node bridge: {exc}") from exc
        result = self._call("launch", {
            "executable_path": self._chrome_path,
            "user_data_dir": str(self._user_data_dir),
            "width": self._width, "height": self._height})
        if not result.get("ok"):
            self._kill()
            raise BrowserError(
                f"headless Chromium launch failed: "
                f"{result.get('error', 'unknown error')} "
                f"(chrome={self._chrome_path})")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._call("close", {}, timeout=10)
                except Exception:
                    pass
                self._kill()
        finally:
            if self._own_profile:
                shutil.rmtree(self._user_data_dir, ignore_errors=True)

    def _kill(self) -> None:
        if self._proc is None:
            return
        try:
            self._proc.kill()
            self._proc.wait(timeout=10)
        except Exception:
            pass
        for stream in (self._proc.stdin, self._proc.stdout,
                       self._proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
        self._proc = None

    # -- protocol -----------------------------------------------------
    def _call(self, cmd: str, params: dict, *, timeout: float = 60.0) -> dict:
        if self._proc is None or self._proc.stdin is None:
            raise BrowserError("bridge process is not running")
        msg_id = next(self._ids)
        try:
            self._proc.stdin.write(json.dumps(
                {"id": msg_id, "cmd": cmd, "params": params}) + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise BrowserError(f"bridge stdin broken ({cmd}): {exc}") from exc
        import select
        deadline = time.monotonic() + timeout
        stdout = self._proc.stdout
        while True:
            if self._proc.poll() is not None:
                err = ""
                try:
                    err = self._proc.stderr.read() \
                        if self._proc.stderr else ""
                except Exception:
                    pass
                raise BrowserError(
                    f"bridge process died during {cmd}: {err[-500:]}")
            if time.monotonic() > deadline:
                raise BrowserError(f"bridge timed out on {cmd}")
            # Wait briefly for a line so a hung bridge cannot block us
            # forever inside readline().
            ready, _, _ = select.select([stdout], [], [], 0.1)
            if not ready:
                continue
            line = stdout.readline() if stdout else ""
            if not line:
                continue
            try:
                reply = json.loads(line)
            except json.JSONDecodeError:
                continue  # bridge chatter on stdout; skip
            if reply.get("id") == msg_id:
                return reply

    def _eval(self, js: str, *args) -> object:
        reply = self._call("eval", {"js": js, "args": list(args)})
        if not reply.get("ok"):
            raise BrowserError(f"page evaluate failed: "
                               f"{reply.get('error', 'unknown')}")
        return reply.get("result")

    # -- Browser interface --------------------------------------------
    def goto(self, url: str, *, timeout: float = 30.0) -> dict:
        reply = self._call("goto", {"url": url, "timeout": timeout * 1000},
                           timeout=timeout + 15)
        if not reply.get("ok"):
            raise BrowserError(f"navigation to {url} failed: "
                               f"{reply.get('error', 'unknown')}")
        return dict(reply.get("result") or {})

    def snapshot(self) -> DomSnapshot:
        result = self._eval(SNAPSHOT_JS)
        if not isinstance(result, dict):
            raise BrowserError("snapshot evaluate returned non-object")
        return DomSnapshot.from_cdp(result.get("elements") or [],
                                    url=result.get("url", ""),
                                    title=result.get("title", ""))

    def query(self, selector: str) -> list[Element]:
        result = self._eval(QUERY_JS, selector)
        if not isinstance(result, list):
            raise BrowserError("query evaluate returned non-list")
        elements = []
        for i, raw in enumerate(result):
            rect_raw = raw.get("rect") or {}
            elements.append(Element(
                tag=str(raw.get("tag", "")).lower(),
                role=None, text=str(raw.get("text", "") or ""),
                rect=Rect(x=float(rect_raw.get("x", 0)),
                          y=float(rect_raw.get("y", 0)),
                          width=float(rect_raw.get("width", 0)),
                          height=float(rect_raw.get("height", 0))),
                visible=True, attrs={}, path=str(raw.get("path", "") or ""),
                index=i))
        return elements

    def screenshot(self) -> bytes:
        reply = self._call("screenshot", {})
        if not reply.get("ok"):
            raise BrowserError(f"screenshot failed: "
                               f"{reply.get('error', 'unknown')}")
        return base64.b64decode(reply["result"]["png_base64"])

    def mouse_click(self, x: float, y: float) -> None:
        reply = self._call("mouse_click", {"x": x, "y": y})
        if not reply.get("ok"):
            raise BrowserError(f"mouse click failed: "
                               f"{reply.get('error', 'unknown')}")

    def type_text(self, text: str) -> None:
        reply = self._call("type", {"text": text})
        if not reply.get("ok"):
            raise BrowserError(f"typing failed: "
                               f"{reply.get('error', 'unknown')}")

    def requery(self, path: str) -> Rect | None:
        result = self._eval(REQUERY_JS, path)
        if result is None:
            return None
        if not isinstance(result, dict):
            raise BrowserError("requery evaluate returned non-object")
        return Rect(x=float(result.get("x", 0)), y=float(result.get("y", 0)),
                    width=float(result.get("width", 0)),
                    height=float(result.get("height", 0)))

    def probe(self, x: float, y: float) -> dict | None:
        result = self._eval(PROBE_JS, x, y)
        if result is None:
            return None
        if not isinstance(result, dict):
            raise BrowserError("probe evaluate returned non-object")
        return dict(result)
