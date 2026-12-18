"""Score the frozen Computer-Use GUI Agent eval set (v1, 100 cases).

Usage, from this directory (or via `evalkit ci <eval_dir>`):
    python3 score.py --split dev|holdout|all

Exit 0 only when every case in the split passes. Every case drives the
real code in-process (guia modules plus tests/fake_browser.py): no live
browser, no network, no model calls. The fake browser models the demo
test page in memory; the live-browser path (real headless Chromium) is
exercised by the demo and by tests/test_bridge.py, not by this set.

Results are written to runs/results-<UTC stamp>.json, never edited.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
PROJECT_DIR = EVAL_DIR.parent
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(PROJECT_DIR / "tests"))

from guia.browser import Browser  # noqa: E402
from guia.click import centre_of, click_element, verify_click_target  # noqa: E402
from guia.diff import (  # noqa: E402
    ImageData, decode_png, diff_images, encode_png,
)
from guia.dom import DomSnapshot, Element, Rect  # noqa: E402
from guia.errors import (  # noqa: E402
    DiffError, ElementNotFoundError, PlanError, StaleElementError,
    VerificationError,
)
from guia.runner import Runner  # noqa: E402
from guia import validate  # noqa: E402
from fake_browser import FakeBrowser  # noqa: E402

ENV = dict(os.environ, PYTHONPATH=str(PROJECT_DIR))
TIMEOUT_S = 30


def load_set():
    with open(EVAL_DIR / "eval_set.json") as fh:
        return json.load(fh)["cases"]


# ---------------------------------------------------------------- compare
def _compare(got, exp):
    """Exact compare, with error/message_contains/criteria support."""
    problems = []
    if "error" in exp:
        if got.get("error") != exp["error"]:
            problems.append(f"error {got.get('error')!r} != {exp['error']!r}")
            return problems
        if "message_contains" in exp and exp["message_contains"] not in (
                got.get("message") or ""):
            problems.append(
                f"message {got.get('message')!r} does not contain "
                f"{exp['message_contains']!r}")
        if "criteria" in exp and got.get("criteria") != exp["criteria"]:
            problems.append(
                f"criteria {got.get('criteria')} != {exp['criteria']}")
        if "evidence_keys" in exp and got.get("evidence_keys") != (
                exp["evidence_keys"]):
            problems.append(
                f"evidence_keys {got.get('evidence_keys')} "
                f"!= {exp['evidence_keys']}")
        return problems
    if got != exp:
        problems.append(f"{got} != {exp}")
    return problems


def _subset_compare(got, exp):
    """Compare only the keys the case expects; *_contains is a substring."""
    problems = []
    for key, want in exp.items():
        if key.endswith("_contains"):
            base = key[: -len("_contains")]
            actual = got.get(base) or ""
            if want not in actual:
                problems.append(
                    f"{base} {actual!r} does not contain {want!r}")
        elif got.get(key) != want:
            problems.append(f"{key} {got.get(key)!r} != {want!r}")
    return problems


def _el_summary(el):
    return {"tag": el.tag, "role": el.role, "text": el.text,
            "path": el.path, "name": el.name, "disabled": el.disabled}


def _snapshot(inp):
    if inp.get("source") == "cdp":
        return DomSnapshot.from_cdp(inp["elements"], url=inp.get("url", ""))
    return DomSnapshot.from_html(inp["html"], url=inp.get("url", ""))


def _apply_setup(browser, setup):
    move = setup.get("move")
    if move:
        browser.move_element(move[0], move[1], move[2])
    for path in setup.get("remove", []):
        browser.remove_element(path)
    overlay = setup.get("overlay")
    if overlay:
        browser.add_overlay(Rect(*overlay["rect"]),
                            text=overlay.get("text", "overlay"))


# ---------------------------------------------------------------- dom
def check_dom(case):
    inp, exp = case["input"], case["expected"]
    op = inp["op"]
    if op in ("meta", "find", "find_one", "text_present", "by_path",
              "hidden_input", "values", "centre_error", "roles", "names",
              "disabled"):
        snap = _snapshot(inp)
    if op == "meta":
        return _compare({"title": snap.title, "url": snap.url,
                         "count": len(snap.elements)}, exp)
    if op == "find":
        matches = snap.find(**inp["criteria"],
                            visible_only=inp.get("visible_only", True))
        if set(exp) == {"first_path"}:
            return _compare(
                {"first_path": matches[0].path if matches else None}, exp)
        return _compare(
            {"matches": [_el_summary(e) for e in matches]}, exp)
    if op == "find_one":
        try:
            el = snap.find_one(**inp["criteria"])
            return _compare({"found": _el_summary(el)}, exp)
        except ElementNotFoundError as exc:
            return _compare({"error": "ElementNotFoundError",
                             "criteria": exc.criteria}, exp)
    if op == "text_present":
        return _compare({t: snap.text_present(t) for t in inp["checks"]},
                        exp)
    if op == "by_path":
        found = []
        for path in inp["paths"]:
            el = snap.by_path(path)
            found.append(el.text if el is not None else None)
        return _compare({"found": found}, exp)
    if op == "hidden_input":
        inputs = snap.find(tag="input")
        return _compare(
            {"inputs": len(inputs),
             "secret_present": any(
                 e.attrs.get("id") == "secret" for e in snap.elements)},
            exp)
    if op == "values":
        return _compare(
            {"values": [e.value for e in snap.find(tag="input")]}, exp)
    if op == "centre_error":
        el = snap.find_one(role="button", text="X")
        try:
            el.centre()
            return ["no error raised"]
        except ValueError:
            return _compare({"error": "ValueError"}, exp)
    if op == "roles":
        return _compare(
            {"roles": [[e.tag, e.role] for e in snap.elements]}, exp)
    if op == "names":
        return _compare(
            {"names": [e.name for e in snap.find(tag="input")]}, exp)
    if op == "disabled":
        return _compare(
            {"disabled": [e.disabled for e in snap.find(tag="button")]},
            exp)
    if op == "rect":
        snap = _snapshot(inp)
        el = snap.elements[0]
        return _compare({"centre": list(el.centre()),
                         "area": el.rect.area}, exp)
    if op == "moved":
        rect = Rect(*inp["rect"])
        return _compare(
            {"moved": [rect.moved_from(Rect(*other))
                       for other in inp["others"]]}, exp)
    return [f"unknown dom op {op!r}"]


# ---------------------------------------------------------------- click
class _StubBrowser:
    """Minimal requery/probe stand-in for click verification."""

    def __init__(self, requery, probe):
        self._requery = Rect(*requery) if requery else None
        self._probe = probe
        self.clicks = []

    def requery(self, path):
        return self._requery

    def probe(self, x, y):
        return self._probe

    def mouse_click(self, x, y):
        self.clicks.append((x, y))


def _element_from_spec(spec):
    return Element(
        tag=spec["tag"], role=spec.get("role"), text=spec.get("text", ""),
        rect=Rect(*spec["rect"]) if spec.get("rect") else None,
        visible=True, attrs=spec.get("attrs", {}),
        path=spec.get("path", ""))


def _click_error(exc):
    return {"error": type(exc).__name__, "message": str(exc)}


def check_click(case):
    inp, exp = case["input"], case["expected"]
    op = inp["op"]
    if op == "centre":
        return _compare(
            {"centre": list(centre_of(Rect(*inp["rect"])))}, exp)
    if op in ("verify", "click", "plan_dict"):
        browser = FakeBrowser()
        el = browser.snapshot().find_one(**inp["target"])
        _apply_setup(browser, inp.get("setup", {}))
        try:
            if op == "verify":
                plan = verify_click_target(browser, el)
                return _compare(
                    {"plan": {"x": plan.x, "y": plan.y,
                              "checks": len(plan.checks)}}, exp)
            if op == "plan_dict":
                plan = verify_click_target(browser, el)
                got = {"plan": {"x": round(plan.x, 1),
                                "y": round(plan.y, 1),
                                "checks": len(plan.checks),
                                "element": plan.as_dict()["element"]}}
                return _compare(got, exp)
            plan = click_element(browser, el)
            return _compare(
                {"plan": {"x": plan.x, "y": plan.y,
                          "checks": len(plan.checks)},
                 "clicks": [list(c) for c in browser.clicks],
                 "panel_visible": browser.snapshot().text_present(
                     "Details for stranger")}, exp)
        except (StaleElementError, ElementNotFoundError) as exc:
            return _compare(_click_error(exc), exp)
    if op == "verify_element":
        if "html" in inp:
            snap = DomSnapshot.from_html(inp["html"])
            el = snap.find_one(**inp["criteria"])
        else:
            el = _element_from_spec(inp["element"])
        try:
            verify_click_target(FakeBrowser(), el)
            return ["no error raised"]
        except (StaleElementError, ElementNotFoundError) as exc:
            return _compare(_click_error(exc), exp)
    if op == "verify_stub":
        el = _element_from_spec(inp["element"])
        browser = _StubBrowser(inp.get("requery"), inp.get("probe"))
        try:
            plan = verify_click_target(browser, el)
            return _compare(
                {"plan": {"x": plan.x, "y": plan.y,
                          "checks": len(plan.checks)}}, exp)
        except (StaleElementError, ElementNotFoundError) as exc:
            return _compare(_click_error(exc), exp)
    return [f"unknown click op {op!r}"]


# ---------------------------------------------------------------- diff
def _image_from_spec(spec):
    rgb = bytes(v for px in spec["pixels"] for v in px)
    return ImageData(width=spec["w"], height=spec["h"], rgb=rgb)


def check_diff(case):
    inp, exp = case["input"], case["expected"]
    op = inp["op"]
    if op == "diff":
        try:
            result = diff_images(_image_from_spec(inp["a"]),
                                 _image_from_spec(inp["b"]),
                                 **inp.get("kwargs", {}))
        except DiffError as exc:
            return _compare({"error": "DiffError", "message": str(exc)},
                            exp)
        got = {"changed_pixels": result.changed_pixels,
               "changed_ratio": result.changed_ratio,
               "bbox": list(result.bbox) if result.bbox else None,
               "changed": result.changed,
               "hash_distance": result.hash_distance}
        return _subset_compare(got, exp)
    if op == "decode":
        try:
            img = decode_png(base64.b64decode(inp["png_b64"]))
        except DiffError as exc:
            return _compare({"error": "DiffError", "message": str(exc)},
                            exp)
        got = {"width": img.width, "height": img.height,
               "pixels": [list(img.pixel(x, y))
                          for y in range(img.height)
                          for x in range(img.width)]}
        return _compare(got, exp)
    if op == "encode_error":
        try:
            encode_png(inp["width"], inp["height"], bytes(inp["rgb"]))
            return ["no error raised"]
        except DiffError as exc:
            return _compare({"error": "DiffError", "message": str(exc)},
                            exp)
    if op == "pixel_sha":
        img = _image_from_spec(inp["image"])
        return _compare({"pixel": list(img.pixel(*inp["at"])),
                         "sha256": img.sha256()}, exp)
    return [f"unknown diff op {op!r}"]


# ---------------------------------------------------------------- validate
def check_validate(case):
    inp, exp = case["input"], case["expected"]
    snap = FakeBrowser().snapshot()
    op = inp["op"]
    try:
        if op == "expect_element":
            el = validate.expect_element(
                snap, role=inp.get("role"), text=inp.get("text"),
                name=inp.get("name"), tag=inp.get("tag"),
                visible_only=inp.get("visible_only", True))
            return _compare({"ok": True,
                             "found": {"tag": el.tag, "text": el.text}},
                            exp)
        if op == "expect_absent":
            validate.expect_absent(
                snap, role=inp.get("role"), text=inp.get("text"),
                name=inp.get("name"), tag=inp.get("tag"))
            return _compare({"ok": True}, exp)
        if op == "expect_text":
            validate.expect_text(snap, inp["text"])
            return _compare({"ok": True}, exp)
        if op == "expect_value":
            validate.expect_value(snap, inp["path"], inp["value"])
            return _compare({"ok": True}, exp)
    except VerificationError as exc:
        return _compare(
            {"error": "VerificationError", "message": str(exc),
             "evidence_keys": sorted(exc.evidence.keys())}, exp)
    return [f"unknown validate op {op!r}"]


# ---------------------------------------------------------------- runner
def check_runner(case):
    inp, exp = case["input"], case["expected"]
    browser = FakeBrowser()
    _apply_setup(browser, inp.get("setup", {}))
    if not isinstance(inp.get("plan"), list):
        try:
            Runner(browser).run(inp["plan"])
            return ["no error raised"]
        except PlanError:
            return _compare({"error": "PlanError"}, exp)
    result = Runner(browser).run(inp["plan"])
    got = {"status": result.status, "failed_step": result.failed_step,
           "steps": len(result.steps),
           "step_statuses": [s.status for s in result.steps],
           "typed": list(browser.typed), "error": result.error}
    if "check_text" in inp:
        got["text_present"] = browser.snapshot().text_present(
            inp["check_text"])
    return _subset_compare(got, exp)


# ---------------------------------------------------------------- browser
def check_browser(case):
    inp, exp = case["input"], case["expected"]
    op = inp["op"]
    if op == "goto_snapshot":
        browser = FakeBrowser()
        info = browser.goto(inp["url"])
        snap = browser.snapshot()
        return _compare(
            {"goto": info, "snapshot_url": snap.url,
             "snapshot_title": snap.title,
             "element_count": len(snap.elements)}, exp)
    if op == "query":
        browser = FakeBrowser()
        by_id = browser.query("#show-btn")
        by_tag = browser.query("button")
        return _compare(
            {"id_query": [{"tag": e.tag, "text": e.text} for e in by_id],
             "tag_query": [e.text for e in by_tag]}, exp)
    if op == "screenshot":
        img = decode_png(FakeBrowser().screenshot())
        return _compare({"width": img.width, "height": img.height,
                         "pixel_0_0": list(img.pixel(0, 0))}, exp)
    if op == "contract":
        browser = FakeBrowser()
        requery_missing = browser.requery("body > nope")
        probe_outside = browser.probe(9999, 9999)
        el = browser.snapshot().find_one(role="button",
                                         text="Show details")
        click_element(browser, el)
        browser.type_text("Ada")
        browser.close()
        return _compare(
            {"requery_missing": requery_missing,
             "probe_outside": probe_outside,
             "clicks": [list(c) for c in browser.clicks],
             "typed": list(browser.typed), "closed": browser.closed},
            exp)
    if op == "abc":
        try:
            Browser()
            return ["no error raised"]
        except TypeError:
            return _compare({"error": "TypeError"}, exp)
    return [f"unknown browser op {op!r}"]


# ---------------------------------------------------------------- cli
def check_cli(case):
    inp = case["input"]["cli"]
    exp = case["expected"]
    args = list(inp["args"])
    tmp_path = None
    try:
        if "$TMPFILE" in args:
            tmp = tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False)
            tmp.write(inp["tmpfile_content"])
            tmp.close()
            tmp_path = tmp.name
            args = [tmp_path if a == "$TMPFILE" else a for a in args]
        proc = subprocess.run(
            [sys.executable, "-m", "guia", *args],
            cwd=str(PROJECT_DIR), env=ENV, capture_output=True, text=True,
            timeout=TIMEOUT_S)
        return _compare({"exit_code": proc.returncode}, exp)
    except subprocess.TimeoutExpired:
        return ["CLI did not exit within 30s"]
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)


CHECKS = {"dom": check_dom, "click": check_click, "diff": check_diff,
          "validate": check_validate, "runner": check_runner,
          "browser": check_browser, "cli": check_cli}


def run_split(cases, split):
    selected = [c for c in cases if split == "all" or c["split"] == split]
    results = []
    for case in selected:
        try:
            problems = CHECKS[case["kind"]](case)
        except Exception as exc:  # noqa: BLE001 - a crashing case fails
            problems = [f"scorer crashed: {type(exc).__name__}: {exc}"]
        ok = not problems
        results.append({"id": case["id"], "kind": case["kind"],
                        "split": case["split"], "ok": ok,
                        "problems": problems})
        print(("PASS " if ok else "FAIL ") + case["id"]
              + ("" if ok else ": " + "; ".join(problems)))
    passed = sum(1 for r in results if r["ok"])
    return results, passed, len(results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=["dev", "holdout", "all"],
                        default="all")
    args = parser.parse_args(argv)
    cases = load_set()
    results, passed, total = run_split(cases, args.split)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    runs_dir = EVAL_DIR / "runs"
    runs_dir.mkdir(exist_ok=True)
    out_path = runs_dir / f"results-{stamp}.json"
    out_path.write_text(json.dumps(
        {"split": args.split, "passed": passed, "total": total,
         "verdict": "GO" if passed == total else "NO-GO",
         "cases": results}, indent=2) + "\n")
    print(f"{args.split}: {passed}/{total} "
          f"{'GO' if passed == total else 'NO-GO'}  ({out_path.name})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
