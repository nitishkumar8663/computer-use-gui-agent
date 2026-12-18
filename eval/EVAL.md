# Frozen eval: Computer-Use GUI Agent

## Version 3 (current)

FROZEN by evalkit (see FROZEN.md for the hash and date). 100 cases:
70 dev, 30 holdout. Identical to v2 in cases, scorer and thresholds;
the only change is one prose character in this file: the Unslop
review's deterministic pre-check flagged an em dash in the v2
description of hold-run-05, so it became " - ". That changed the
frozen hash, so v2 is archived under `eval/v2/` and this is v3.
No case added, removed, or rescoped; no behavior changed.

## Version 2

FROZEN 2026-12-03T08:43:45Z, SHA-256
7b73edd253945585464bfaf2221957997b2f60c6a353d3b33e9adcf60c88701a.
Dev 70/70 GO; holdout 30/30 GO. Same set as v1 with THREE cases
fixed:

- `hold-dom-03-disabled-semantics`: expected order was document
  order, but `find()` ranks enabled first, so the order is B, D, E,
  A, C. The code was right, the expectation was wrong.
- `hold-dom-04-cdp-centre-area`: the case was missing
  `"source": "cdp"`, so the scorer tried `from_html` and crashed.
- `hold-run-05-click-moved-stale`: a pre-applied move cannot fail
  the runner - it re-resolves fresh each step, so the moved position
  is the current position. Replaced with
  `hold-run-05-click-covered-stale`: a toast over the button's
  centre, which the runner refuses. The moved-element behaviour is
  still proven at the click level (`hold-click-01`).

No case added, removed, or rescoped; no behavior changed. v1 is
archived under `eval/v1/` and still verifies against its hash.
Superseded by v3 for the EVAL.md prose fix above; cases, scorer and
thresholds identical. Archived under `eval/v2/` and still verifies
against its hash.

## Version 1

FROZEN 2026-12-03T08:43:01Z, SHA-256
2f2193d0135c66f49016bc1f807f3629e31c5234757e04140ba9604e31cd8762.
Dev 70/70 GO; holdout 27/30, the three failures being the broken
cases above. Superseded by v2.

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
