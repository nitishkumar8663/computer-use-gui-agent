"""Generate the frozen 100-case eval set for the Computer-Use GUI Agent.

Deterministic: every case drives the real code in-process (guia modules
plus tests/fake_browser.py) with no live browser, no network, no model
calls. Expected values were derived by hand from the source
(guia/dom.py, click.py, diff.py, validate.py, runner.py, browser.py)
and the demo transcript, then checked by the dev run before freezing.

Layout: 100 cases, 70 dev / 30 holdout, 7 kinds. The generator is
frozen with the set: rerunning it must reproduce eval_set.json
byte-for-byte (no timestamps, no randomness; zlib level fixed).

Self-check: after writing the set, run ``python3 score.py --split dev``
from this directory. All 70 dev cases must pass against the current
code before freezing. A dev failure means either the expectation is
wrong (check it against the source, fix the expectation) or the code
is wrong (fix the code, then re-run).
"""

import base64
import hashlib
import json
import struct
import zlib
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent

W = [255, 255, 255]
K = [0, 0, 0]


# ---------------------------------------------------------------- PNG help
def _chunk(ctype, payload):
    return (struct.pack(">I", len(payload)) + ctype + payload
            + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))


def _png(width, height, rows, color_type=2, bit_depth=8, interlace=0,
         palette=None, idat_override=None):
    """rows: one bytes object per scanline, filter byte included."""
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type,
                       0, 0, interlace)
    out = bytearray(b"\x89PNG\r\n\x1a\n")
    out += _chunk(b"IHDR", ihdr)
    if palette is not None:
        out += _chunk(b"PLTE", palette)
    if idat_override is not None:
        out += _chunk(b"IDAT", idat_override)
    else:
        out += _chunk(b"IDAT", zlib.compress(b"".join(rows), level=6))
    out += _chunk(b"IEND", b"")
    return bytes(out)


def _rgb_png(width, height, pixels, color_type=2):
    """pixels: flat row-major list of channel tuples, filter 0 rows."""
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    rows = []
    i = 0
    for _y in range(height):
        row = bytearray([0])
        for _x in range(width):
            row.extend(pixels[i])
            i += 1
        rows.append(bytes(row))
    return _png(width, height, rows, color_type=color_type)


def _b64(data):
    return base64.b64encode(data).decode()


def _solid(w, h, rgb):
    return [list(rgb)] * (w * h)


# ---------------------------------------------------------------- fixtures
FIXTURE_A = """<html><head><title>Test</title></head><body>
<button>Save</button>
<button>Save changes</button>
<button disabled>Save draft</button>
<a href="/x">Save as</a>
<input type="text" placeholder="Name" aria-label="Full name">
<input type="checkbox" aria-label="Subscribe">
<button style="display:none">Hidden save</button>
</body></html>"""

ROLES_HTML = """<html><head><title>T</title></head><body><nav><a href="#">x</a></nav><h1>H</h1><input type="submit" value="Go"><input type="checkbox"><select><option>o</option></select><textarea></textarea><img src="x.png"><ul><li>i</li></ul><table></table><form></form><main></main><header></header><footer></footer></body></html>"""

NAME_HTML = """<input type="text" aria-label="A" placeholder="B" id="c" name="d">
<input type="text" placeholder="B" id="c" name="d">
<input type="text" id="c" name="d">
<input type="text" name="d">
<input type="text">"""

DISABLED_HTML = """<button disabled>A</button><button disabled="false">B</button><button disabled="true">C</button><button disabled="0">D</button><button disabled="">E</button>"""

VALUE_HTML = """<input type="text" value="hello"><input type="text">"""

HIDDEN_INPUT_HTML = """<input id="secret" type="hidden" value="nope"><input id="shown" type="text">"""

SHOW_BTN_PATH = "body > button:nth-of-type(1)"
RESET_BTN_PATH = "body > button:nth-of-type(2)"
NAME_FIELD_PATH = "body > input:nth-of-type(1)"

DEMO_PLAN = [
    {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
    {"action": "screenshot", "name": "before"},
    {"action": "find", "role": "textbox", "name": "Name",
     "as": "name_field"},
    {"action": "type", "target": "name_field", "text": "Ada Lovelace"},
    {"action": "find", "role": "button", "text": "Show details",
     "as": "show_btn"},
    {"action": "click", "target": "show_btn"},
    {"action": "wait_for", "text": "Details visible.", "timeout": 5},
    {"action": "verify", "text": "Details for Ada Lovelace"},
    {"action": "screenshot", "name": "after"},
    {"action": "diff", "before": "before", "after": "after",
     "expect": "changed"},
]


def _el(tag, role, text, path, name="", disabled=False):
    return {"tag": tag, "role": role, "text": text, "path": path,
            "name": name, "disabled": disabled}


SAVE = _el("button", "button", "Save",
           "html > body:nth-of-type(1) > button:nth-of-type(1)")
SAVE_CHANGES = _el("button", "button", "Save changes",
                   "html > body:nth-of-type(1) > button:nth-of-type(2)")
SAVE_DRAFT = _el("button", "button", "Save draft",
                 "html > body:nth-of-type(1) > button:nth-of-type(3)",
                 disabled=True)
SAVE_AS = _el("a", "link", "Save as",
              "html > body:nth-of-type(1) > a:nth-of-type(1)")
NAME_INPUT = _el("input", "textbox", "",
                 "html > body:nth-of-type(1) > input:nth-of-type(1)",
                 name="Full name")
CHECKBOX = _el("input", "checkbox", "",
               "html > body:nth-of-type(1) > input:nth-of-type(2)",
               name="Subscribe")
HIDDEN_SAVE = _el("button", "button", "Hidden save",
                  "html > body:nth-of-type(1) > button:nth-of-type(4)")


def C(case_id, split, kind, inp, exp, notes):
    return {"id": case_id, "split": split, "kind": kind,
            "input": inp, "expected": exp, "notes": notes}


CASES = []

# ---------------------------------------------------------------- dom (26)
CASES += [
    C("dev-dom-01-meta", "dev", "dom",
      {"op": "meta", "html": FIXTURE_A, "url": "http://x/test"},
      {"title": "Test", "url": "http://x/test", "count": 11},
      "from_html: title, url and element count for fixture A."),
    C("dev-dom-02-find-exact", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"text": "Save"}},
      {"matches": [SAVE, SAVE_CHANGES, SAVE_AS, SAVE_DRAFT]},
      "Exact text first, then prefix matches in document order, "
      "disabled last."),
    C("dev-dom-03-find-role-text", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"role": "button", "text": "Save"}},
      {"matches": [SAVE, SAVE_CHANGES, SAVE_DRAFT]},
      "Role filter drops the link; ranking as above."),
    C("dev-dom-04-find-exact-changes", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"text": "Save changes"}},
      {"matches": [SAVE_CHANGES]},
      "Exact match only: 'Save' does not contain 'Save changes'."),
    C("dev-dom-05-find-case-insensitive", "dev", "dom",
      {"op": "find",
       "html": "<html><body><button>Hello World</button>"
               "<button>Goodbye</button></body></html>",
       "criteria": {"text": "hello world"}},
      {"matches": [_el("button", "button", "Hello World",
                       "html > body:nth-of-type(1) "
                       "> button:nth-of-type(1)")]},
      "Text matching is case-insensitive."),
    C("dev-dom-06-find-disabled-only-match", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"text": "draft"}},
      {"matches": [SAVE_DRAFT]},
      "A disabled element is still found when it is the only match."),
    C("dev-dom-07-find-textbox", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"role": "textbox"}},
      {"matches": [NAME_INPUT]},
      "Input type text has implicit role textbox."),
    C("dev-dom-08-find-name-exact", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"name": "Full name"}},
      {"matches": [NAME_INPUT]},
      "Name matches aria-label exactly."),
    C("dev-dom-09-find-name-contains", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"name": "Name"}},
      {"matches": [NAME_INPUT]},
      "Name matches as a substring of 'Full name'."),
    C("dev-dom-10-find-hidden-excluded", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"text": "Hidden save"}, "visible_only": True},
      {"matches": []},
      "display:none element excluded by default."),
    C("dev-dom-11-find-hidden-included", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"text": "Hidden save"}, "visible_only": False},
      {"matches": [HIDDEN_SAVE]},
      "visible_only=False finds the hidden button."),
    C("dev-dom-12-find-tag-input", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"tag": "input"}},
      {"matches": [NAME_INPUT, CHECKBOX]},
      "Tag filter, document order on a score tie."),
    C("dev-dom-13-find-checkbox", "dev", "dom",
      {"op": "find", "html": FIXTURE_A,
       "criteria": {"role": "checkbox"}},
      {"matches": [CHECKBOX]},
      "Input type checkbox has implicit role checkbox."),
    C("dev-dom-14-find-one-subscribe-missing", "dev", "dom",
      {"op": "find_one", "html": FIXTURE_A,
       "criteria": {"text": "Subscribe"}},
      {"error": "ElementNotFoundError"},
      "aria-label is a name, not text: no element text says Subscribe."),
    C("dev-dom-15-find-one-missing-criteria", "dev", "dom",
      {"op": "find_one", "html": FIXTURE_A,
       "criteria": {"role": "button", "text": "Nope"}},
      {"error": "ElementNotFoundError",
       "criteria": {"role": "button", "text": "Nope"}},
      "find_one raises with the criteria attached."),
    C("dev-dom-16-text-present", "dev", "dom",
      {"op": "text_present", "html": FIXTURE_A,
       "checks": ["Save changes", "banana", "Hidden save"]},
      {"Save changes": True, "banana": False, "Hidden save": False},
      "text_present is substring, visible-only, case-insensitive."),
    C("dev-dom-17-by-path", "dev", "dom",
      {"op": "by_path", "html": FIXTURE_A,
       "paths": ["html > body:nth-of-type(1) > button:nth-of-type(1)",
                 "body > nope"]},
      {"found": ["Save", None]},
      "by_path returns the element text or None."),
    C("dev-dom-18-hidden-input", "dev", "dom",
      {"op": "hidden_input", "html": HIDDEN_INPUT_HTML},
      {"inputs": 1, "secret_present": False},
      "type=hidden inputs are not GUI elements."),
    C("dev-dom-19-value", "dev", "dom",
      {"op": "values", "html": VALUE_HTML},
      {"values": ["hello", ""]},
      "Input value comes from the attribute; absent means empty."),
    C("dev-dom-20-centre-no-rect", "dev", "dom",
      {"op": "centre_error", "html": "<button>X</button>"},
      {"error": "ValueError"},
      "An element from raw HTML has no bounding box to click."),
    C("hold-dom-01-roles", "holdout", "dom",
      {"op": "roles", "html": ROLES_HTML},
      {"roles": [
          ["html", None], ["head", None], ["title", None],
          ["body", None], ["nav", "navigation"], ["a", "link"],
          ["h1", "heading"], ["input", "button"], ["input", "checkbox"],
          ["select", "combobox"], ["option", None],
          ["textarea", "textbox"], ["img", "img"], ["ul", "list"],
          ["li", "listitem"], ["table", "table"], ["form", "form"],
          ["main", "main"], ["header", "banner"],
          ["footer", "contentinfo"]]},
      "Implicit ARIA roles for every tag the agent clicks and types in."),
    C("hold-dom-02-name-precedence", "holdout", "dom",
      {"op": "names", "html": NAME_HTML},
      {"names": ["A", "B", "c", "d", ""]},
      "Accessible name: aria-label, then placeholder, then id, then name."),
    C("hold-dom-03-disabled-semantics", "holdout", "dom",
      {"op": "disabled", "html": DISABLED_HTML},
      {"disabled": [False, False, False, True, True]},
      "Bare disabled means disabled; 'false' and '0' and '' do not. "
      "find() ranks enabled first, so the order is B, D, E, A, C."),
    C("hold-dom-04-cdp-centre-area", "holdout", "dom",
      {"op": "rect", "source": "cdp", "elements": [
          {"tag": "button", "role": "button", "text": "Go",
           "rect": {"x": 10, "y": 20, "width": 100, "height": 40},
           "visible": True, "attrs": {"id": "go"},
           "path": "body > button:nth-of-type(1)"}]},
      {"centre": [60.0, 40.0], "area": 4000.0},
      "CDP snapshot: centre is the click point, area is width x height."),
    C("hold-dom-05-area-tiebreak", "holdout", "dom",
      {"op": "find", "source": "cdp", "elements": [
          {"tag": "button", "role": "button", "text": "Go",
           "rect": {"x": 0, "y": 0, "width": 100, "height": 40},
           "visible": True, "attrs": {},
           "path": "body > button:nth-of-type(1)"},
          {"tag": "button", "role": "button", "text": "Go",
           "rect": {"x": 0, "y": 0, "width": 50, "height": 40},
           "visible": True, "attrs": {},
           "path": "body > button:nth-of-type(2)"}],
       "criteria": {"role": "button", "text": "Go"}},
      {"first_path": "body > button:nth-of-type(2)"},
      "On a score tie the smaller area wins."),
    C("hold-dom-06-moved-from", "holdout", "dom",
      {"op": "moved",
       "rect": [10, 20, 100, 40],
       "others": [[12, 20, 100, 40], [12.5, 20, 100, 40],
                  [10, 20, 103, 40]]},
      {"moved": [False, True, True]},
      "Moved means any edge moved by more than 2px; exactly 2px is not."),
]

# ---------------------------------------------------------------- click (13)
SHOW = {"role": "button", "text": "Show details"}
CASES += [
    C("dev-click-01-centre", "dev", "click",
      {"op": "centre", "rect": [10, 20, 100, 40]},
      {"centre": [60.0, 40.0]},
      "Click point is the centre of the bounding box."),
    C("dev-click-02-verify-happy", "dev", "click",
      {"op": "verify", "target": SHOW},
      {"plan": {"x": 120.0, "y": 225.0, "checks": 2}},
      "Show details rect (40,200,160,50) centres at (120, 225); "
      "rect-stable and elementFromPoint checks both pass."),
    C("dev-click-03-click-element", "dev", "click",
      {"op": "click", "target": SHOW},
      {"plan": {"x": 120.0, "y": 225.0, "checks": 2},
       "clicks": [[120.0, 225.0]], "panel_visible": True},
      "A real mouse click lands and the fake page reacts: panel visible."),
    C("dev-click-04-moved-2px-ok", "dev", "click",
      {"op": "verify", "target": SHOW,
       "setup": {"move": [SHOW_BTN_PATH, 2, 0]}},
      {"plan": {"x": 122.0, "y": 225.0, "checks": 2}},
      "A 2px drift is within tolerance; the plan uses the new centre."),
    C("dev-click-05-removed", "dev", "click",
      {"op": "verify", "target": SHOW,
       "setup": {"remove": [SHOW_BTN_PATH]}},
      {"error": "ElementNotFoundError", "message_contains": "vanished"},
      "An element that vanished before the click is not clicked."),
    C("dev-click-06-no-rect", "dev", "click",
      {"op": "verify_element", "html": "<button>Show details</button>",
       "criteria": {"role": "button", "text": "Show details"}},
      {"error": "StaleElementError", "message_contains": "no bounding box"},
      "An element from raw HTML cannot be clicked: no geometry."),
    C("dev-click-07-no-path", "dev", "click",
      {"op": "verify_element",
       "element": {"tag": "button", "role": "button", "text": "X",
                   "rect": [40, 200, 160, 50], "path": "",
                   "attrs": {}}},
      {"error": "StaleElementError", "message_contains": "no element path"},
      "Without a path the element cannot be re-queried."),
    C("dev-click-08-plan-dict", "dev", "click",
      {"op": "plan_dict", "target": SHOW},
      {"plan": {"x": 120.0, "y": 225.0, "checks": 2,
                "element": "<button role=button text='Show details' "
                           "path=body > button:nth-of-type(1)>"}},
      "ClickPlan serialises with rounded coordinates and the element "
      "description."),
    C("dev-click-09-stub-requery-none", "dev", "click",
      {"op": "verify_stub",
       "element": {"tag": "button", "role": "button", "text": "X",
                   "rect": [40, 200, 160, 50],
                   "path": "body > button:nth-of-type(1)", "attrs": {}},
       "requery": None,
       "probe": {"tag": "button", "text": "X",
                 "path": "body > button:nth-of-type(1)"}},
      {"error": "ElementNotFoundError", "message_contains": "vanished"},
      "Requery returning None means the element is gone."),
    C("hold-click-01-moved-3px-stale", "holdout", "click",
      {"op": "verify", "target": SHOW,
       "setup": {"move": [SHOW_BTN_PATH, 3, 0]}},
      {"error": "StaleElementError", "message_contains": "moved"},
      "A 3px move is past the 2px tolerance: refuse, no click sent."),
    C("hold-click-02-overlay-covers", "holdout", "click",
      {"op": "verify", "target": SHOW,
       "setup": {"overlay": {"rect": [100, 210, 60, 30],
                             "text": "toast"}}},
      {"error": "StaleElementError",
       "message_contains": "wrong element under the cursor"},
      "A modal over the centre means the click would land wrong: refuse."),
    C("hold-click-03-descendant-probe", "holdout", "click",
      {"op": "verify_stub",
       "element": {"tag": "button", "role": "button", "text": "X",
                   "rect": [40, 200, 160, 50],
                   "path": "body > button:nth-of-type(1)", "attrs": {}},
       "requery": [40, 200, 160, 50],
       "probe": {"tag": "span", "text": "icon",
                 "path": "body > button:nth-of-type(1) "
                         "> span:nth-of-type(1)"}},
      {"plan": {"x": 120.0, "y": 225.0, "checks": 2}},
      "A click on a child span still lands on the button: allowed."),
    C("hold-click-04-probe-none", "holdout", "click",
      {"op": "verify_stub",
       "element": {"tag": "button", "role": "button", "text": "X",
                   "rect": [40, 200, 160, 50],
                   "path": "body > button:nth-of-type(1)", "attrs": {}},
       "requery": [40, 200, 160, 50],
       "probe": None},
      {"error": "StaleElementError",
       "message_contains": "nothing under the cursor"},
      "Nothing under the cursor: the page may have scrolled away."),
]

# ---------------------------------------------------------------- diff (26)
def _grid(w, h, fn):
    return {"w": w, "h": h,
            "pixels": [list(fn(x, y)) for y in range(h) for x in range(w)]}


_WHITE_10 = _grid(10, 10, lambda x, y: W)
_ONE_PIXEL = _grid(10, 10, lambda x, y: K if (x, y) == (7, 3) else W)
_CHECKER = _grid(8, 8, lambda x, y: W if (x + y) % 2 == 0 else K)
_CHECKER_INV = _grid(8, 8, lambda x, y: K if (x + y) % 2 == 0 else W)
_HALF = _grid(8, 8, lambda x, y: K if x < 4 else W)
_WHITE_8 = _grid(8, 8, lambda x, y: W)
_GREY_PNG = _b64(_rgb_png(2, 1, [(77,), (200,)], color_type=0))
_PALETTE_PNG = _b64(_png(2, 1, [bytes([0, 0, 1])], color_type=3,
                         palette=bytes([255, 0, 0, 0, 255, 0])))
_RGBA_PNG = _b64(_rgb_png(2, 1, [(255, 0, 0, 0), (0, 0, 255, 255)],
                          color_type=6))
_GREY_ALPHA_PNG = _b64(_rgb_png(2, 1, [(100, 128), (255, 255)],
                                color_type=4))
_SUB_PNG = _b64(_png(3, 1, [bytes([1, 10, 20, 30, 5, 5, 5, 5, 5, 5])]))
_UP_PNG = _b64(_png(1, 2, [bytes([0, 10, 20, 30]),
                           bytes([2, 5, 5, 5])]))
_AVG_PNG = _b64(_png(1, 2, [bytes([0, 100, 100, 100]),
                            bytes([3, 10, 10, 10])]))
_PAETH_PNG = _b64(_png(2, 2, [bytes([0, 100, 100, 100, 100, 100, 100]),
                              bytes([4, 10, 10, 10, 10, 10, 10])]))
_INTERLACED_PNG = _b64(_png(2, 2, [bytes([0, 0, 0, 0, 0, 0, 0]),
                                   bytes([0, 0, 0, 0, 0, 0, 0])],
                              interlace=1))
_BIT16_PNG = _b64(_png(2, 1, [bytes([0, 0, 0, 0, 0, 0, 0])],
                       bit_depth=16))
_TYPE1_PNG = _b64(_png(2, 1, [bytes([0, 0, 0])], color_type=1))
_NOPLTE_PNG = _b64(_png(2, 1, [bytes([0, 0, 1])], color_type=3))
_BAD_SIG = _b64(b"definitely not a png")
_TRUNC_HDR = _b64(b"\x89PNG\r\n\x1a\n\x00\x00")
_BAD_IDAT = _b64(_png(2, 2, [bytes([0, 0, 0, 0, 0, 0, 0]),
                             bytes([0, 0, 0, 0, 0, 0, 0])],
                        idat_override=b"\x00\x01\x02\x03"))
_PIXEL_SHA = hashlib.sha256(
    bytes([10, 20, 30, 200, 100, 50])).hexdigest()[:16]

CASES += [
    C("dev-diff-01-identical", "dev", "diff",
      {"op": "diff", "a": _WHITE_10, "b": _WHITE_10},
      {"changed_pixels": 0, "changed_ratio": 0.0, "bbox": None,
       "changed": False, "hash_distance": 0},
      "Identical screenshots: no diff at all."),
    C("dev-diff-02-one-pixel", "dev", "diff",
      {"op": "diff", "a": _WHITE_10, "b": _ONE_PIXEL},
      {"changed_pixels": 1, "changed_ratio": 0.01,
       "bbox": [7, 3, 7, 3], "changed": True},
      "One black pixel at (7,3) in a 10x10 white page."),
    C("dev-diff-03-threshold-12", "dev", "diff",
      {"op": "diff",
       "a": {"w": 2, "h": 2, "pixels": [[100, 100, 100]] * 4},
       "b": {"w": 2, "h": 2,
             "pixels": [[112, 100, 100], [100, 100, 100],
                        [100, 100, 100], [100, 100, 100]]}},
      {"changed_pixels": 0, "changed": False},
      "A 12-level difference is noise, not a change (strictly greater)."),
    C("dev-diff-04-all-change", "dev", "diff",
      {"op": "diff",
       "a": {"w": 2, "h": 2, "pixels": [W] * 4},
       "b": {"w": 2, "h": 2, "pixels": [K] * 4}},
      {"changed_pixels": 4, "changed_ratio": 1.0, "bbox": [0, 0, 1, 1],
       "changed": True, "hash_distance": 25},
      "White to black: everything changed. The 2x2 downsample leaves "
      "empty cells valued 0, so white hashes to 25 bits set and black "
      "to 0."),
    C("dev-diff-05-half-split", "dev", "diff",
      {"op": "diff", "a": _HALF, "b": _WHITE_8},
      {"changed_pixels": 32, "changed_ratio": 0.5,
       "bbox": [0, 0, 3, 7], "changed": True, "hash_distance": 32},
      "Left half black vs all white: 32 pixels, hash distance 32."),
    C("dev-diff-06-min-ratio", "dev", "diff",
      {"op": "diff",
       "a": {"w": 4, "h": 4, "pixels": [W] * 16},
       "b": {"w": 4, "h": 4,
             "pixels": [K] + [W] * 15},
       "kwargs": {"min_changed_ratio": 0.1}},
      {"changed_pixels": 1, "changed_ratio": 0.0625, "changed": False},
      "One pixel in 16 is below a 0.1 minimum ratio: not changed."),
    C("dev-diff-07-size-mismatch", "dev", "diff",
      {"op": "diff",
       "a": {"w": 2, "h": 2, "pixels": [W] * 4},
       "b": {"w": 3, "h": 3, "pixels": [W] * 9}},
      {"error": "DiffError",
       "message_contains": "screenshot sizes differ"},
      "Different viewport sizes mid-run is an error, not a diff."),
    C("dev-diff-08-grey-decode", "dev", "diff",
      {"op": "decode", "png_b64": _GREY_PNG},
      {"width": 2, "height": 1,
       "pixels": [[77, 77, 77], [200, 200, 200]]},
      "Grey PNG expands to RGB triplets."),
    C("dev-diff-09-palette-decode", "dev", "diff",
      {"op": "decode", "png_b64": _PALETTE_PNG},
      {"width": 2, "height": 1,
       "pixels": [[255, 0, 0], [0, 255, 0]]},
      "Palette indices resolve through the PLTE chunk."),
    C("dev-diff-10-rgba-decode", "dev", "diff",
      {"op": "decode", "png_b64": _RGBA_PNG},
      {"width": 2, "height": 1,
       "pixels": [[255, 255, 255], [0, 0, 255]]},
      "Transparent red over white is white; opaque blue is blue."),
    C("dev-diff-11-sub-filter", "dev", "diff",
      {"op": "decode", "png_b64": _SUB_PNG},
      {"width": 3, "height": 1,
       "pixels": [[10, 20, 30], [15, 25, 35], [20, 30, 40]]},
      "Sub-filtered row reconstructs by adding the left neighbour."),
    C("dev-diff-12-up-filter", "dev", "diff",
      {"op": "decode", "png_b64": _UP_PNG},
      {"width": 1, "height": 2,
       "pixels": [[10, 20, 30], [15, 25, 35]]},
      "Up-filtered row adds the row above."),
    C("dev-diff-13-average-filter", "dev", "diff",
      {"op": "decode", "png_b64": _AVG_PNG},
      {"width": 1, "height": 2,
       "pixels": [[100, 100, 100], [60, 60, 60]]},
      "Average filter predicts (left + above) / 2; left is 0 here."),
    C("dev-diff-14-palette-no-plte", "dev", "diff",
      {"op": "decode", "png_b64": _NOPLTE_PNG},
      {"error": "DiffError",
       "message_contains": "palette PNG without PLTE"},
      "A palette PNG with no PLTE chunk is rejected."),
    C("dev-diff-15-bit-depth", "dev", "diff",
      {"op": "decode", "png_b64": _BIT16_PNG},
      {"error": "DiffError",
       "message_contains": "bit depth 16 not supported"},
      "Only 8-bit PNGs are supported."),
    C("dev-diff-16-truncated-header", "dev", "diff",
      {"op": "decode", "png_b64": _TRUNC_HDR},
      {"error": "DiffError",
       "message_contains": "truncated PNG chunk header"},
      "Two bytes after the signature is not a chunk header."),
    C("dev-diff-17-encode-length", "dev", "diff",
      {"op": "encode_error", "width": 2, "height": 2,
       "rgb": [1, 2, 3, 4, 5, 6, 7, 8, 9]},
      {"error": "DiffError",
       "message_contains": "rgb length does not match"},
      "encode_png refuses RGB data of the wrong length."),
    C("dev-diff-18-pixel-sha", "dev", "diff",
      {"op": "pixel_sha",
       "image": {"w": 2, "h": 1,
                 "pixels": [[10, 20, 30], [200, 100, 50]]},
       "at": [1, 0]},
      {"pixel": [200, 100, 50], "sha256": _PIXEL_SHA},
      "Pixel access and the short RGB hash."),
    C("hold-diff-01-threshold-13", "holdout", "diff",
      {"op": "diff",
       "a": {"w": 2, "h": 2, "pixels": [[100, 100, 100]] * 4},
       "b": {"w": 2, "h": 2,
             "pixels": [[113, 100, 100], [100, 100, 100],
                        [100, 100, 100], [100, 100, 100]]}},
      {"changed_pixels": 1, "changed_ratio": 0.25,
       "bbox": [0, 0, 0, 0], "changed": True},
      "A 13-level difference is a real change."),
    C("hold-diff-02-checkerboard", "holdout", "diff",
      {"op": "diff", "a": _CHECKER, "b": _CHECKER_INV},
      {"changed_pixels": 64, "changed_ratio": 1.0,
       "bbox": [0, 0, 7, 7], "changed": True, "hash_distance": 64},
      "Inverted checkerboard: every pixel changed, hashes complementary."),
    C("hold-diff-03-grey-alpha", "holdout", "diff",
      {"op": "decode", "png_b64": _GREY_ALPHA_PNG},
      {"width": 2, "height": 1,
       "pixels": [[177, 177, 177], [255, 255, 255]]},
      "Grey+alpha composites on white: (100*128 + 255*127) // 255 = 177."),
    C("hold-diff-04-paeth-filter", "holdout", "diff",
      {"op": "decode", "png_b64": _PAETH_PNG},
      {"width": 2, "height": 2,
       "pixels": [[100, 100, 100], [100, 100, 100],
                  [110, 110, 110], [120, 120, 120]]},
      "Paeth filter picks the best predictor per pixel."),
    C("hold-diff-05-interlaced", "holdout", "diff",
      {"op": "decode", "png_b64": _INTERLACED_PNG},
      {"error": "DiffError",
       "message_contains": "interlaced PNG not supported"},
      "Interlaced PNGs are rejected."),
    C("hold-diff-06-colour-type", "holdout", "diff",
      {"op": "decode", "png_b64": _TYPE1_PNG},
      {"error": "DiffError",
       "message_contains": "colour type 1 not supported"},
      "Colour type 1 is not a PNG colour type the codec knows."),
    C("hold-diff-07-bad-signature", "holdout", "diff",
      {"op": "decode", "png_b64": _BAD_SIG},
      {"error": "DiffError",
       "message_contains": "not a PNG file"},
      "Non-PNG bytes are rejected on the signature."),
    C("hold-diff-08-corrupt-idat", "holdout", "diff",
      {"op": "decode", "png_b64": _BAD_IDAT},
      {"error": "DiffError",
       "message_contains": "IDAT decompression failed"},
      "Garbage IDAT bytes fail zlib decompression."),
]

# ---------------------------------------------------------------- validate (10)
CASES += [
    C("dev-val-01-element-found", "dev", "validate",
      {"op": "expect_element", "role": "button", "text": "Show details"},
      {"ok": True, "found": {"tag": "button", "text": "Show details"}},
      "The expected button is on the page."),
    C("dev-val-02-element-missing-evidence", "dev", "validate",
      {"op": "expect_element", "role": "button",
       "text": "No such button"},
      {"error": "VerificationError",
       "message_contains": "no element matches",
       "evidence_keys": ["criteria", "elements", "snapshot_excerpt",
                         "url"]},
      "A missing element raises with evidence attached."),
    C("dev-val-03-text-present", "dev", "validate",
      {"op": "expect_text", "text": "GUI Agent Test Page"},
      {"ok": True},
      "The page title text is present."),
    C("dev-val-04-absent-ok", "dev", "validate",
      {"op": "expect_absent", "role": "region", "text": "Details for"},
      {"ok": True},
      "The details panel is hidden, so it is absent."),
    C("dev-val-05-value-match", "dev", "validate",
      {"op": "expect_value", "path": NAME_FIELD_PATH, "value": ""},
      {"ok": True},
      "The empty name field holds the empty value."),
    C("dev-val-06-value-mismatch", "dev", "validate",
      {"op": "expect_value", "path": NAME_FIELD_PATH, "value": "Ada"},
      {"error": "VerificationError",
       "message_contains": "typing did not land"},
      "A value that does not match means the typing did not land."),
    C("dev-val-07-hidden-visible-true", "dev", "validate",
      {"op": "expect_element", "role": "region",
       "visible_only": True},
      {"error": "VerificationError"},
      "A hidden region is not found with visible_only=True."),
    C("hold-val-01-text-absent", "holdout", "validate",
      {"op": "expect_text", "text": "banana"},
      {"error": "VerificationError",
       "message_contains": "not found on the page"},
      "Absent text raises with the text in the message."),
    C("hold-val-02-absent-present", "holdout", "validate",
      {"op": "expect_absent", "role": "button", "text": "Show details"},
      {"error": "VerificationError",
       "message_contains": "still present"},
      "A present element fails an absence check."),
    C("hold-val-03-hidden-visible-false", "holdout", "validate",
      {"op": "expect_element", "role": "region",
       "visible_only": False},
      {"ok": True, "found": {"tag": "div", "text": ""}},
      "visible_only=False finds the hidden panel (empty text)."),
]

# ---------------------------------------------------------------- runner (18)
CASES += [
    C("dev-run-01-demo-plan", "dev", "runner",
      {"plan": DEMO_PLAN, "check_text": "Details for Ada Lovelace"},
      {"status": "completed", "steps": 10,
       "step_statuses": ["ok"] * 10, "typed": ["Ada Lovelace"],
       "text_present": True},
      "The demo plan end to end: type, click, verify, diff changed."),
    C("dev-run-02-click-expect-met", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "click", "role": "button", "text": "Show details",
           "expect": {"text": "Details visible."}}]},
      {"status": "completed", "steps": 2},
      "Post-click expectation checked on the fresh snapshot."),
    C("dev-run-03-verify-absent-ok", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "verify_absent", "text": "Details for"}]},
      {"status": "completed", "steps": 2},
      "The panel is hidden at the start, so absence verifies."),
    C("dev-run-04-wait-for-present", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "wait_for", "text": "GUI Agent Test Page",
           "timeout": 5}]},
      {"status": "completed", "steps": 2},
      "wait_for returns at once when the element is already there."),
    C("dev-run-05-diff-unchanged-ok", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "screenshot", "name": "a"},
          {"action": "screenshot", "name": "b"},
          {"action": "diff", "before": "a", "after": "b",
           "expect": "unchanged"}]},
      {"status": "completed", "steps": 4},
      "Two screenshots with no action between them are unchanged."),
    C("dev-run-06-click-reset", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "click", "role": "button", "text": "Show details"},
          {"action": "click", "role": "button", "text": "Reset"},
          {"action": "verify_absent", "text": "Details for"}]},
      {"status": "completed", "steps": 4},
      "Reset hides the panel again; absence verifies after."),
    C("dev-run-07-empty-plan", "dev", "runner",
      {"plan": []},
      {"status": "completed", "steps": 0},
      "An empty plan completes with no steps."),
    C("dev-run-08-diff-no-shots", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "diff", "before": "a", "after": "b",
           "expect": "changed"}]},
      {"status": "failed", "failed_step": 1,
       "error_contains": "diff needs"},
      "Diff without earlier screenshots is a plan error."),
    C("dev-run-09-unknown-action", "dev", "runner",
      {"plan": [{"action": "teleport", "url": "http://x/"}]},
      {"status": "failed", "failed_step": 0,
       "error_contains": "unknown action"},
      "An unknown action fails its step."),
    C("dev-run-10-unknown-target", "dev", "runner",
      {"plan": [{"action": "click", "target": "never_bound"}]},
      {"status": "failed", "failed_step": 0,
       "error_contains": "unknown target"},
      "A click on an unbound name fails its step."),
    C("dev-run-11-click-missing", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "click", "role": "button",
           "text": "No such button"}]},
      {"status": "failed", "failed_step": 1},
      "Clicking a missing element fails the run."),
    C("dev-run-12-verify-absent-after-show", "dev", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "click", "role": "button", "text": "Show details"},
          {"action": "verify_absent", "text": "Details for"}]},
      {"status": "failed", "failed_step": 2},
      "After showing, the panel text is present: absence fails."),
    C("hold-run-01-click-expect-unmet", "holdout", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "click", "role": "button", "text": "Show details",
           "expect": {"text": "This never appears"}}]},
      {"status": "failed", "failed_step": 1},
      "A click whose post-click expectation is unmet fails the run."),
    C("hold-run-02-verify-stops-run", "holdout", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "verify", "text": "This text is not on the page"},
          {"action": "find", "role": "textbox", "name": "Name",
           "as": "name_field"},
          {"action": "type", "target": "name_field",
           "text": "SHOULD NOT"}]},
      {"status": "failed", "failed_step": 1, "steps": 2, "typed": []},
      "A failed verification stops the run: later steps never execute."),
    C("hold-run-03-wait-for-timeout", "holdout", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "wait_for", "text": "Never appears",
           "timeout": 0.2}]},
      {"status": "failed", "failed_step": 1,
       "error_contains": "timed out"},
      "wait_for gives up after its timeout and fails the run."),
    C("hold-run-04-diff-unchanged-after-change", "holdout", "runner",
      {"plan": DEMO_PLAN[:-1] + [
          {"action": "diff", "before": "before", "after": "after",
           "expect": "unchanged"}]},
      {"status": "failed", "failed_step": 9,
       "error_contains": "page changed"},
      "The demo plan changed the page, so 'unchanged' is wrong."),
    C("hold-run-05-click-covered-stale", "holdout", "runner",
      {"plan": [
          {"action": "goto", "url": "http://127.0.0.1:1/test_page.html"},
          {"action": "click", "role": "button",
           "text": "Show details"}],
       "setup": {"overlay": {"rect": [100, 210, 60, 30],
                             "text": "toast"}}},
      {"status": "failed", "failed_step": 1,
       "error_contains": "wrong element under the cursor"},
      "A toast over the button's centre means the click would land "
      "wrong: the runner refuses it. (A pre-applied move cannot fail "
      "the runner: it re-resolves fresh each step.)"),
    C("hold-run-06-plan-not-list", "holdout", "runner",
      {"plan": {"action": "goto"}},
      {"error": "PlanError"},
      "A plan that is not a list raises PlanError."),
]

# ---------------------------------------------------------------- browser (5)
CASES += [
    C("dev-bro-01-goto-snapshot", "dev", "browser",
      {"op": "goto_snapshot",
       "url": "http://127.0.0.1:1/test_page.html"},
      {"goto": {"url": "http://127.0.0.1:1/test_page.html",
                "title": "GUI Agent Test Page"},
       "snapshot_url": "http://127.0.0.1:1/test_page.html",
       "snapshot_title": "GUI Agent Test Page",
       "element_count": 6},
      "goto returns url and title; the snapshot carries both plus 6 "
      "elements."),
    C("dev-bro-02-query", "dev", "browser",
      {"op": "query"},
      {"id_query": [{"tag": "button", "text": "Show details"}],
       "tag_query": ["Show details", "Reset"]},
      "query by #id finds one; query by tag finds both buttons."),
    C("dev-bro-03-screenshot", "dev", "browser",
      {"op": "screenshot"},
      {"width": 64, "height": 40, "pixel_0_0": [255, 255, 255]},
      "A fresh screenshot is a 64x40 white PNG."),
    C("hold-bro-01-contract", "holdout", "browser",
      {"op": "contract"},
      {"requery_missing": None, "probe_outside": None,
       "clicks": [[120.0, 225.0]], "typed": ["Ada"], "closed": True},
      "requery/probe return None off-page; clicks and typing are "
      "recorded; close shuts the browser down."),
    C("hold-bro-02-abc", "holdout", "browser",
      {"op": "abc"},
      {"error": "TypeError"},
      "The Browser interface cannot be instantiated directly."),
]

# ---------------------------------------------------------------- cli (2)
CASES += [
    C("dev-cli-01-missing-plan", "dev", "cli",
      {"cli": {"args": ["run", "no-such-plan.json"]}},
      {"exit_code": 2},
      "A missing plan file exits 2."),
    C("hold-cli-01-non-list-plan", "holdout", "cli",
      {"cli": {"args": ["run", "$TMPFILE"],
               "tmpfile_content": "{\"not\": \"a list\"}"}},
      {"exit_code": 2},
      "A plan file that is not a JSON list exits 2."),
]


def main():
    data = {"version": "1", "cases": CASES}
    dev = sum(1 for c in CASES if c["split"] == "dev")
    hold = sum(1 for c in CASES if c["split"] == "holdout")
    assert len(CASES) == 100, f"{len(CASES)} cases, want 100"
    assert dev == 70, f"{dev} dev cases, want 70"
    assert hold == 30, f"{hold} holdout cases, want 30"
    ids = [c["id"] for c in CASES]
    assert len(set(ids)) == len(ids), "duplicate case ids"
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    (EVAL_DIR / "eval_set.json").write_text(text, encoding="utf-8")
    print(f"wrote {len(CASES)} cases ({dev} dev / {hold} holdout)")


if __name__ == "__main__":
    main()
