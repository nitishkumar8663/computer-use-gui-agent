# Computer-Use GUI Agent

Automate the 80% of software that has no API: parse the DOM, find the
control, click it with a real mouse, and *prove* on the page that the
click did what it was supposed to do. Stdlib-only Python; the only
non-Python part is a thin Node CDP bridge (`guia/cdp_bridge.js`) that
owns the Puppeteer connection and makes no decisions.

## The action / verification loop

Every step runs the same loop - act, then prove it on the page:

```
snapshot (DOM) → find element (ranked) → re-verify coordinates
  → real mouse click at the centre → fresh snapshot → verify
  the expected element/state is present → screenshot diff
```

- **DOM parsing** (`guia/dom.py`) - a page becomes a queryable element
  tree (tag, role, text, bounding box, visibility, value) from a CDP
  snapshot or from raw HTML. `find(role=, text=, name=, tag=)` ranks
  deterministically: exact text beats prefix beats contains, role
  match beats bare text, enabled beats disabled.
- **Coordinate clicking** (`guia/click.py`) - click point is the centre
  of the bounding box. Immediately before the click, the agent
  re-queries the element by path (gone? stale), compares its current
  rect (moved > 2px? stale), and checks `elementFromPoint` at the
  centre (something else under the cursor - a modal, a toast? refuse).
  The click itself is real mouse input via CDP
  (`Input.dispatchMouseEvent`), never `el.click()`.
- **Screenshot diffing** (`guia/diff.py`) - pure-stdlib PNG decoding
  (no Pillow, no numpy): per-pixel diff with a noise threshold,
  changed-pixel ratio, bounding box of the changed region, and an
  average-hash distance. A diff proves the action had a *visible*
  effect; it never proves the *right* effect - that is validation's job.
- **Visual element validation** (`guia/validate.py`) - after each
  action, a fresh snapshot must contain the expected element/text/value.
  On failure it raises with the evidence attached (what was expected,
  what the page actually showed, a snapshot excerpt).
- **Task runner** (`guia/runner.py`) - a small plan language (list of
  steps: `goto`, `find`, `click`, `type`, `wait_for`, `verify`,
  `verify_absent`, `screenshot`, `diff`), executed with per-step
  verification and a full step log (JSONL + transcript + `result.json`).
  A failed verification **stops the run** and reports - it never claims
  success past a failed check.

## Hard-won lessons it encodes

These come from the Spark's own Puppeteer automation (X/Medium
scripts under `team/`), not from generic browser-automation advice:

- **Verify on the page, never trust a running script.** A script that
  ran is not proof a post landed, a button worked, or text was typed.
  This agent re-reads the DOM after every action and only then reports
  success. (The X thread poster learned this the hard way: a running
  script, no tweets.)
- **Real mouse clicks only.** `el.click()` on an X `[role="menuitem"]`
  silently did nothing - no dialog, no action. Only `page.mouse.click()`
  at the element's bounding-box centre opened the confirm dialog.
  `guia` has no `el.click()` path at all.
- **One browser job at a time, and never the signed-in one.** The
  bridge launches its *own* headless Chromium with its *own* throwaway
  profile. It never connects to the headed Chromium on CDP port 9222
  and never touches the signed-in X/Medium sessions.
- **Scope queries to the visible container.** The X composer renders
  two `tweetTextarea_0` elements (modal + timeline behind it); queries
  must target the visible one. `find()` excludes hidden elements by
  default for the same reason.
- **Keep the bridge thin.** The Node side is transport only - evaluate,
  mouse, keyboard, screenshot, navigate. All ranking, verification,
  and planning live in Python, where they can be unit-tested without
  a browser.

## Run the demo

The demo proves the agent against a **local test page served from this
machine** - it never drives the live X/Medium accounts.

```bash
python demo/demo.py
```

It serves `demo/test_page.html` on 127.0.0.1, launches the agent's own
headless Chromium, and runs `demo/plan.json`: navigate → screenshot
"before" → type "Ada Lovelace" into the name field → click
"Show details" → verify the panel "Details for Ada Lovelace" is on the
page → screenshot "after" → diff (must show a change).

Evidence lands in `demo/evidence/`: `transcript.txt`, `result.json`,
`step_log.jsonl`, `before.png`, `after.png`, `diff.json`, plus a
one-page `evidence.txt` (also copied to `demo/evidence.txt`).

If headless Chromium cannot launch, the demo falls back to an HTTP +
DOM-parse run and says so plainly in the evidence - it never claims a
browser run that did not happen. (`python demo/demo.py --fallback-only`
forces the fallback.)

## Run the tests

```bash
python -m unittest discover -s tests -v
```

Covers: DOM parsing (find by role/text, ranking, hidden/disabled
handling), coordinate computation and stale-element detection,
screenshot diff (identical → no diff, changed region → diff with
bounding box, PNG codec incl. filters/colour types), visual
validation, plan execution against a fake browser (happy path + a
failing verification that stops the run), and - in
`tests/test_bridge.py` - the CDP bridge against a real headless
Chromium on the local test page. The bridge test skips cleanly if
Chromium cannot launch; the demo is the live proof in that case.

## Run a plan by hand

```bash
python -m guia run demo/plan.json --out runs/my-run
# (plan URLs use {BASE} only in the demo; a hand-written plan needs
# a real URL in its goto step)
```

## Pointing it at a real site (design, not wired in)

1. Write a plan JSON with the site's URL and the controls to drive,
   found by role/text the way the demo does - no code changes needed
   for a new site, only a new plan.
2. For login-gated or legacy portals: launch the bridge against a
   Chromium profile that is already signed in (pass a persistent
   `user_data_dir`), or add a `login` step that types credentials  - 
   credentials never belong in a plan file; pass them via environment.
3. For flaky portals: add `wait_for` steps before each interaction and
   keep the per-step `expect` fields - the run stops at the first
   thing that is not on the page, with the evidence attached.
4. Never point it at a live account you cannot afford to disturb
   without a dry run against a staging copy first.

## Layout

```
guia/
    __init__.py     # public API
    errors.py       # GuiaError, StaleElementError, VerificationError, ...
    dom.py          # Element/Rect/DomSnapshot, find + ranking, HTML parser
    diff.py         # stdlib PNG codec, pixel diff, average hash
    click.py        # centre computation, pre-click verification, click
    validate.py     # expect_element / expect_text / expect_value / absent
    browser.py      # Browser interface + CdpBridgeBrowser + in-page JS
    cdp_bridge.js   # thin Node transport (puppeteer-core), no decisions
    runner.py       # plan language, per-step verification, step log
    cli.py          # python -m guia run plan.json
demo/
    test_page.html  # local page the demo drives (no API, no network)
    plan.json       # the demo plan
    demo.py         # serves the page, runs the plan, writes evidence
    evidence/       # step log, screenshots, diff, transcript (from a run)
tests/
    fake_browser.py # in-memory Browser for unit tests
    test_dom.py test_diff.py test_click.py test_validate.py
    test_runner.py test_bridge.py   # bridge test: real Chromium, skips if absent
```

## What it is not (v1 limits)

- **No vision / no model.** Element finding is DOM-based; a control
  that exists only as pixels (canvas, images of text) cannot be found.
  Visual validation means "the expected element is in the DOM and
  visible", not OCR.
- **No multi-tab / multi-page flows.** One page at a time, mirroring
  the Spark's one-browser-job rule.
- **No retries inside a step.** A failed verification stops the run;
  retry policy belongs to the caller (cf. the Durable Agent State Machine's durable runner).
- **No iframes, shadow DOM, or file-upload handling yet.** The snapshot
  walks `body *` of the top frame only.
- **Coordinates are viewport coordinates.** Pages that move content
  under the cursor between snapshot and click are refused, not chased.
- **Screenshots are viewport-only**, 1280x800 by default.
```

## Environment

- Python >= 3.11, stdlib only (no pip dependencies).
- Node + `puppeteer-core` for the bridge - it loads from `NODE_PATH`,
  from the Spark's shared medium-puppeteer install, or from
  `GUIA_PUPPETEER_PATH`.
- A Chromium binary for the bridge - `GUIA_CHROME_PATH`, or
  `chromium-browser` / `chromium` on `PATH`. The bridge launches its
  own headless instance with a throwaway profile; it never uses the
  signed-in headed Chromium.
