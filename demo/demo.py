"""Demo: prove the GUI agent against a LOCAL test page, with evidence.

Serves demo/test_page.html from the Spark itself (127.0.0.1, ephemeral
port), launches the agent's OWN headless Chromium (own throwaway
profile - never the signed-in headed browser, never X/Medium), and
runs demo/plan.json: navigate, screenshot, type a name, click "Show
details", verify the panel appeared, screenshot again, diff.

Evidence lands in demo/evidence/:
  transcript.txt / result.json / step_log.jsonl - the full step log
  before.png / after.png / diff.json - the screenshot-diff proof
  evidence.txt - one-page human summary (also written at demo/evidence.txt)

If the headless browser cannot launch, the demo FALLS BACK to a
local HTTP + DOM-parse run (fetch the page, parse it, run the
find/ranking checks) and says so plainly in the evidence - it never
claims a browser run that did not happen.

Usage: python demo/demo.py [--fallback-only]
Exit code 0 only when the run completed and every verification passed.
"""

from __future__ import annotations

import functools
import http.server
import json
import sys
import threading
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from guia.browser import CdpBridgeBrowser  # noqa: E402
from guia.dom import DomSnapshot  # noqa: E402
from guia.errors import GuiaError  # noqa: E402
from guia.runner import Runner  # noqa: E402


def serve_local(directory: Path):
    """Serve a directory on 127.0.0.1, ephemeral port. Returns (server, port)."""
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def load_plan(base_url: str) -> list[dict]:
    plan = json.loads((HERE / "plan.json").read_text(encoding="utf-8"))
    for step in plan:
        if step.get("url"):
            step["url"] = step["url"].replace("{BASE}", base_url)
    return plan


def write_summary(evidence_dir: Path, *, mode: str, lines: list[str]) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    text = (f"== GUI agent demo - {mode} ==\n"
            f"ran: {stamp}\n"
            f"evidence dir: {evidence_dir.relative_to(ROOT) if evidence_dir.is_relative_to(ROOT) else evidence_dir}\n\n"
            + "\n".join(lines) + "\n")
    (evidence_dir / "evidence.txt").write_text(text, encoding="utf-8")
    (HERE / "evidence.txt").write_text(text, encoding="utf-8")
    return evidence_dir / "evidence.txt"


def run_browser_demo(base_url: str, evidence_dir: Path) -> tuple[bool, list[str]]:
    """Full browser run. Returns (passed, summary lines)."""
    plan = load_plan(base_url)
    with CdpBridgeBrowser() as browser:
        runner = Runner(browser, run_dir=evidence_dir,
                        run_id="demo")
        result = runner.run(plan)
    diff = {}
    diff_path = evidence_dir / "diff.json"
    if diff_path.exists():
        diff = json.loads(diff_path.read_text(encoding="utf-8"))
    lines = [
        "mode: LIVE BROWSER (own headless Chromium, own throwaway profile)",
        f"page: {base_url}/test_page.html",
        f"plan: {len(plan)} steps, demo/plan.json",
        "",
        result.transcript(),
        "",
        f"screenshot diff: {json.dumps(diff)}",
        "before/after PNGs: before.png, after.png in this directory",
    ]
    if result.ok:
        lines.append("PASS: typed 'Ada Lovelace', clicked 'Show details', "
                     "panel 'Details for Ada Lovelace' verified on-page, "
                     "screenshot diff proves the visible change.")
    else:
        lines.append(f"FAIL: {result.error}")
    return result.ok, lines


def run_fallback_demo(base_url: str, evidence_dir: Path) -> tuple[bool, list[str]]:
    """No-browser fallback: HTTP fetch + DOM parse + find/ranking checks."""
    url = f"{base_url}/test_page.html"
    with urllib.request.urlopen(url, timeout=10) as resp:
        html = resp.read().decode("utf-8")
    snapshot = DomSnapshot.from_html(html, url=url)
    button = snapshot.find_one(role="button", text="Show details")
    field = snapshot.find_one(role="textbox", name="Name")
    ranked = snapshot.find(text="details")
    lines = [
        "mode: FALLBACK - HTTP + DOM parse only (no browser ran)",
        f"page fetched: {url} ({len(html)} bytes)",
        f"parsed elements: {len(snapshot.elements)}",
        f"find button 'Show details': {button.describe()}",
        f"find textbox name 'Name': {field.describe()}",
        f"find text 'details': {len(ranked)} matches, best: "
        f"{ranked[0].describe() if ranked else 'none'}",
        "",
        "What did NOT run: no headless Chromium, no coordinate click, "
        "no typing, no screenshots, no screenshot diff. The browser "
        "steps were not faked - they were skipped and are listed here.",
        "PASS (fallback scope): DOM parsing + find/ranking verified "
        "against the live-served local page.",
    ]
    (evidence_dir / "fallback_dom.txt").write_text(
        snapshot.describe(limit=30) + "\n", encoding="utf-8")
    return True, lines


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    fallback_only = "--fallback-only" in argv
    evidence_dir = HERE / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    server, port = serve_local(HERE)
    base_url = f"http://127.0.0.1:{port}"
    try:
        if fallback_only:
            passed, lines = run_fallback_demo(base_url, evidence_dir)
            mode = "FALLBACK (requested)"
        else:
            try:
                passed, lines = run_browser_demo(base_url, evidence_dir)
                mode = "LIVE BROWSER"
            except GuiaError as exc:
                print(f"browser unavailable ({exc}) - falling back to "
                      f"HTTP + DOM parse", file=sys.stderr)
                passed, lines = run_fallback_demo(base_url, evidence_dir)
                mode = "FALLBACK (browser unavailable)"
    finally:
        server.shutdown()
    summary = write_summary(evidence_dir, mode=mode, lines=lines)
    print("\n".join(lines))
    print(f"\nevidence: {summary}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
