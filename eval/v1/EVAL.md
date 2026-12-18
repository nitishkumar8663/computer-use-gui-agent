# Frozen eval: Computer-Use GUI Agent

## Version 1 (current)

FROZEN by evalkit (see FROZEN.md for the hash and date). 100 cases:
70 dev, 30 holdout. Every case drives the real code in-process (guia
modules plus tests/fake_browser.py) with no live browser, no network,
no model calls. The fake browser models the demo test page in memory.

Do not edit after freezing: any change to the cases, the scorer, or
the pass thresholds invalidates the result. If a case is found broken
(ambiguous setup, wrong expected value), record a dated freeze
amendment in FROZEN.md BEFORE the holdout run, with the reason. The
holdout runs once, and a holdout failure is reported, not tuned away.
Dev is for tuning.

## What this proves

The agent's whole loop, minus the live browser: DOM parsing and
ranked finding, coordinate clicking with pre-click verification,
stdlib PNG decoding and pixel diffing, visual validation, the plan
runner with per-step verification and stop-on-failure, the Browser
interface contract, and the CLI's argument errors.

## What this does not prove

The live-browser path (real headless Chromium through the Node CDP
bridge) is exercised by the demo (`python demo/demo.py`, evidence in
`demo/evidence/`) and by tests/test_bridge.py, not by this frozen
set: a live browser cannot be frozen. There is no model or vision in
this project: element finding is DOM-based, and visual validation
means "the expected element is in the DOM and visible".

## Cases

100 cases in `eval_set.json`: 70 dev, 30 holdout. Each case names an
operation and the exact result the code must produce. `kind` names the
behavior the case proves.

| kind | dev | holdout | what it proves |
|---|---|---|---|
| dom | 20 | 6 | HTML/CDP parsing, implicit roles, ranked find, hidden/disabled handling, name precedence, rect geometry |
| click | 9 | 4 | centre computation, pre-click verification, stale detection (moved / vanished / covered / nothing under cursor) |
| diff | 18 | 8 | PNG codec (colour types, filters, errors), pixel diff ratios and bounding boxes, average hash |
| validate | 7 | 3 | expect_element / text / value / absent, evidence on failure |
| runner | 12 | 6 | demo plan end to end, stop-on-failure, plan errors, wait_for, diff expectations |
| browser | 3 | 2 | goto/snapshot/query/screenshot, the Browser contract, ABC |
| cli | 1 | 1 | missing plan file and non-list plan both exit 2 |

## Pass threshold

100% dev, 100% holdout. A case that produces a different value, a
different error, or a different step outcome fails.
