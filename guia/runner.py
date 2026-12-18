"""Task runner - a small plan language executed with per-step
verification and a full step log.

Plan format: a JSON list of steps. Each step is an object with an
``action`` plus its fields:

  {"action": "goto", "url": "http://127.0.0.1:8000/test_page.html"}
  {"action": "find", "role": "button", "text": "Show details",
   "as": "details_btn"}                     # binds a named element
  {"action": "click", "target": "details_btn"}   # or inline role/text
  {"action": "type", "target": "name_field", "text": "Ada"}
  {"action": "wait_for", "role": "button", "text": "Reset",
   "timeout": 5}
  {"action": "verify", "role": "heading", "text": "Details shown"}
  {"action": "verify", "text": "Details for Ada"}   # text anywhere
  {"action": "verify_absent", "text": "Loading…"}
  {"action": "screenshot", "name": "before"}        # stored in run dir
  {"action": "diff", "before": "before", "after": "after",
   "expect": "changed"}                     # or "unchanged"

Rules, no exceptions:

- Every step is verified before the run moves on. ``click`` re-verifies
  the target's coordinates immediately before the mouse event; ``type``
  re-reads the input's value afterwards; ``verify`` re-reads the DOM.
- A failed verification STOPS the run. The result reports ``failed``,
  names the step, and keeps the evidence. It never claims success.
- Every step is logged (action, status, milliseconds, detail,
  evidence) to a JSONL log and a human-readable transcript.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import validate
from .click import click_element
from .diff import diff_png_bytes
from .dom import DomSnapshot, Element
from .errors import GuiaError, PlanError, VerificationError

ACTIONS = {"goto", "find", "click", "type", "wait_for", "verify",
           "verify_absent", "screenshot", "diff"}


@dataclass
class StepRecord:
    index: int
    action: str
    status: str  # "ok" | "failed" | "skipped"
    ms: float
    detail: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"index": self.index, "action": self.action,
                "status": self.status, "ms": round(self.ms, 1),
                "detail": self.detail}


@dataclass
class RunResult:
    run_id: str
    status: str  # "completed" | "failed"
    steps: list[StepRecord] = field(default_factory=list)
    error: str = ""
    failed_step: int | None = None

    @property
    def ok(self) -> bool:
        return self.status == "completed"

    def as_dict(self) -> dict:
        return {"run_id": self.run_id, "status": self.status,
                "error": self.error, "failed_step": self.failed_step,
                "steps": [s.as_dict() for s in self.steps]}

    def transcript(self) -> str:
        lines = [f"run {self.run_id}: {self.status}"]
        for step in self.steps:
            detail = json.dumps(step.detail) if step.detail else ""
            lines.append(f"  [{step.index}] {step.action}: {step.status} "
                         f"({step.ms:.0f}ms) {detail}")
        if self.error:
            lines.append(f"  FAILED: {self.error}")
        return "\n".join(lines)


class Runner:
    """Executes a plan against a Browser, verifying every step."""

    def __init__(self, browser, *, run_dir: str | Path | None = None,
                 run_id: str = "run"):
        self.browser = browser
        self.run_id = run_id
        self.run_dir = Path(run_dir) if run_dir else None
        if self.run_dir:
            self.run_dir.mkdir(parents=True, exist_ok=True)
        self.named: dict[str, Element] = {}   # "as" bindings
        self.shots: dict[str, bytes] = {}     # named screenshots
        self.steps: list[StepRecord] = []
        self._log_path = (self.run_dir / "step_log.jsonl") \
            if self.run_dir else None

    # -- public -------------------------------------------------------
    def run(self, plan: list[dict]) -> RunResult:
        if not isinstance(plan, list):
            raise PlanError("plan must be a list of step objects")
        result = RunResult(run_id=self.run_id, status="completed")
        for i, step in enumerate(plan):
            record = self._execute(i, step)
            self.steps.append(record)
            result.steps.append(record)
            if record.status == "failed":
                result.status = "failed"
                result.error = record.detail.get("error", "step failed")
                result.failed_step = i
                break
            if record.status == "skipped":
                continue
        self._write_log(result)
        return result

    @classmethod
    def run_plan(cls, browser, plan: list[dict], **kwargs) -> RunResult:
        return cls(browser, **kwargs).run(plan)

    # -- steps --------------------------------------------------------
    def _execute(self, index: int, step: dict) -> StepRecord:
        started = time.monotonic()
        if not isinstance(step, dict) or "action" not in step:
            return self._record(index, step, "failed",
                                time.monotonic() - started,
                                {"error": "step must be an object with "
                                          "'action'"})
        action = step["action"]
        if action not in ACTIONS:
            return self._record(index, step, "failed",
                                time.monotonic() - started,
                                {"error": f"unknown action {action!r}; "
                                          f"known: {sorted(ACTIONS)}"})
        try:
            detail = getattr(self, f"_step_{action}")(step)
            return self._record(index, step, "ok",
                                time.monotonic() - started, detail or {})
        except GuiaError as exc:
            detail = {"error": str(exc)}
            evidence = getattr(exc, "evidence", None) or \
                getattr(exc, "observed", None)
            if evidence:
                detail["evidence"] = evidence
            return self._record(index, step, "failed",
                                time.monotonic() - started, detail)
        except Exception as exc:  # bug or browser crash: still a failed step
            return self._record(index, step, "failed",
                                time.monotonic() - started,
                                {"error": f"{type(exc).__name__}: {exc}"})

    def _record(self, index, step, status, elapsed, detail) -> StepRecord:
        record = StepRecord(index=index,
                            action=step.get("action", "?") if isinstance(
                                step, dict) else "?",
                            status=status, ms=elapsed * 1000, detail=detail)
        if self._log_path:
            with open(self._log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record.as_dict()) + "\n")
        return record

    def _write_log(self, result: RunResult) -> None:
        if not self.run_dir:
            return
        (self.run_dir / "result.json").write_text(
            json.dumps(result.as_dict(), indent=2), encoding="utf-8")
        (self.run_dir / "transcript.txt").write_text(
            result.transcript() + "\n", encoding="utf-8")

    # -- step implementations -----------------------------------------
    def _fresh_snapshot(self) -> DomSnapshot:
        return self.browser.snapshot()

    def _resolve(self, step: dict) -> Element:
        """Element for a step: a bound name, or a fresh find."""
        if "target" in step:
            name = step["target"]
            if name not in self.named:
                raise PlanError(f"unknown target {name!r} - bind it first "
                                f"with a 'find' step")
            # Re-find the live element: the binding is a path, the page
            # may have changed since it was bound.
            bound = self.named[name]
            snapshot = self._fresh_snapshot()
            live = snapshot.by_path(bound.path) if bound.path else None
            if live is None:
                raise VerificationError(
                    f"bound element {name!r} ({bound.describe()}) is gone")
            return live
        criteria = {k: step[k] for k in ("role", "text", "name", "tag")
                    if k in step}
        if not criteria:
            raise PlanError("click/type/find needs 'target' or "
                            "role/text/name/tag criteria")
        return self._fresh_snapshot().find_one(**criteria)

    def _step_goto(self, step: dict) -> dict:
        url = step.get("url")
        if not url:
            raise PlanError("goto needs 'url'")
        info = self.browser.goto(url, timeout=float(step.get("timeout", 30)))
        return {"url": info.get("url", url), "title": info.get("title", "")}

    def _step_find(self, step: dict) -> dict:
        element = self._resolve(step) if "target" not in step else \
            self._fresh_snapshot().find_one(**{
                k: step[k] for k in ("role", "text", "name", "tag")
                if k in step})
        name = step.get("as")
        if name:
            self.named[name] = element
        return {"found": element.describe(),
                **({"as": name} if name else {})}

    def _step_click(self, step: dict) -> dict:
        element = self._resolve(step)
        plan = click_element(self.browser, element)
        # Post-click proof: if the step names an expectation, check it now.
        detail = {"clicked": plan.as_dict()}
        if "expect" in step:
            detail["expect"] = self._check_expect(step["expect"])
        return detail

    def _step_type(self, step: dict) -> dict:
        text = step.get("text")
        if text is None:
            raise PlanError("type needs 'text'")
        element = self._resolve(step)
        click_element(self.browser, element)  # focus with a real click
        self.browser.type_text(text)
        # Verify the text actually landed in the field.
        live = self._fresh_snapshot().by_path(element.path)
        if live is None:
            raise VerificationError(
                f"field {element.describe()} vanished after typing")
        if live.value != text:
            raise VerificationError(
                f"typing did not land in {element.describe()}: "
                f"value is {live.value!r}, expected {text!r}",
                evidence={"path": element.path, "actual": live.value,
                          "expected": text})
        return {"typed_into": element.describe(), "chars": len(text)}

    def _step_wait_for(self, step: dict) -> dict:
        timeout = float(step.get("timeout", 10))
        criteria = {k: step[k] for k in ("role", "text", "name", "tag")
                    if k in step}
        if not criteria:
            raise PlanError("wait_for needs role/text/name/tag criteria")
        deadline = time.monotonic() + timeout
        while True:
            matches = self._fresh_snapshot().find(**criteria)
            if matches:
                return {"found": matches[0].describe(),
                        "waited_ms": round(
                            (timeout - max(deadline - time.monotonic(), 0))
                            * 1000)}
            if time.monotonic() >= deadline:
                raise VerificationError(
                    f"wait_for timed out after {timeout}s: no element "
                    f"matches {criteria}",
                    evidence={"criteria": criteria,
                              "timeout": timeout})
            time.sleep(0.2)

    def _step_verify(self, step: dict) -> dict:
        snapshot = self._fresh_snapshot()
        if "text" in step and not any(
                k in step for k in ("role", "name", "tag")):
            # Bare text: assert it appears anywhere on the page.
            validate.expect_text(snapshot, step["text"])
            return {"verified_text": step["text"]}
        criteria = {k: step[k] for k in ("role", "text", "name", "tag")
                    if k in step}
        if not criteria:
            raise PlanError("verify needs role/text/name/tag")
        el = validate.expect_element(snapshot, **criteria)
        return {"verified": el.describe()}

    def _step_verify_absent(self, step: dict) -> dict:
        criteria = {k: step[k] for k in ("role", "text", "name", "tag")
                    if k in step}
        if not criteria:
            raise PlanError("verify_absent needs role/text/name/tag")
        validate.expect_absent(self._fresh_snapshot(), **criteria)
        return {"verified_absent": criteria}

    def _step_screenshot(self, step: dict) -> dict:
        name = step.get("name")
        if not name:
            raise PlanError("screenshot needs 'name'")
        png = self.browser.screenshot()
        self.shots[name] = png
        if self.run_dir:
            (self.run_dir / f"{name}.png").write_bytes(png)
        from hashlib import sha256
        return {"name": name, "bytes": len(png),
                "sha256": sha256(png).hexdigest()[:16]}

    def _step_diff(self, step: dict) -> dict:
        before = self.shots.get(step.get("before", ""))
        after = self.shots.get(step.get("after", ""))
        if before is None or after is None:
            raise PlanError("diff needs 'before'/'after' naming earlier "
                            "screenshot steps")
        result = diff_png_bytes(before, after)
        expect = step.get("expect", "changed")
        if expect == "changed" and not result.changed:
            raise VerificationError(
                "screenshot diff: page did not change, but the plan "
                "expected a change",
                evidence=result.summary())
        if expect == "unchanged" and result.changed:
            raise VerificationError(
                "screenshot diff: page changed, but the plan expected no "
                "change",
                evidence=result.summary())
        if self.run_dir:
            (self.run_dir / "diff.json").write_text(
                json.dumps(result.summary(), indent=2), encoding="utf-8")
        return {"diff": result.summary(), "expect": expect}

    def _check_expect(self, expect: dict) -> dict:
        """Post-click expectation: {"role":..., "text":...} or {"text":...}."""
        if not isinstance(expect, dict):
            raise PlanError("'expect' must be an object")
        snapshot = self._fresh_snapshot()
        if set(expect) == {"text"}:
            validate.expect_text(snapshot, expect["text"])
            return {"verified_text": expect["text"]}
        criteria = {k: expect[k] for k in ("role", "text", "name", "tag")
                    if k in expect}
        el = validate.expect_element(snapshot, **criteria)
        return {"verified": el.describe()}
