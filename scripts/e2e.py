#!/usr/bin/env python3
"""Real-browser end-to-end test with Playwright against a live uvicorn server.

Covers every view (overview, traces, trace detail + replay, replay queue,
guardrails, regression gate, dataset benchmark), asserts on the rendered DOM,
fails on any console error / page error / failed HTTP request, and writes
screenshots to docs/screenshots/.

Usage:  python3 scripts/e2e.py
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import uvicorn  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from evalgate.dataset import load_dataset  # noqa: E402
from evalgate.pipeline import EvalGate  # noqa: E402
from evalgate.policy import load_policy  # noqa: E402
from evalgate.server.app import create_app  # noqa: E402
from evalgate.store import Store  # noqa: E402

SHOTS = ROOT / "docs" / "screenshots"
DB = ROOT / "runs" / "e2e.db"
REPORT = ROOT / "runs" / "e2e-report.json"


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def prepare_syslibs() -> None:
    """Prepend bundled Chromium system libraries (libnspr4 etc.) when the host lacks them."""
    candidates = [
        "/workspace/.tools/syslibs/usr/lib/x86_64-linux-gnu",
        "/workspace/.local/aptlibs/root/usr/lib/x86_64-linux-gnu",
    ]
    existing = [p for p in candidates if Path(p, "libnspr4.so").exists() or Path(p, "libnspr4.so.0").exists()]
    if existing:
        current = os.environ.get("LD_LIBRARY_PATH", "")
        os.environ["LD_LIBRARY_PATH"] = ":".join(existing + ([current] if current else []))


def launch_browser(playwright):  # type: ignore[no-untyped-def]
    return playwright.chromium.launch()


def wait_text(page: Page, selector: str, needle: str, timeout: int = 8000) -> None:
    page.wait_for_function(
        "([sel, needle]) => { const el = document.querySelector(sel); return !!el && (el.textContent || '').includes(needle); }",
        arg=[selector, needle],
        timeout=timeout,
    )


def main() -> int:
    prepare_syslibs()
    SHOTS.mkdir(parents=True, exist_ok=True)
    if DB.exists():
        DB.unlink()
    scenarios = load_dataset()
    policy = load_policy()
    store = Store(DB)
    engine = EvalGate(policy, store)
    baseline = engine.run_variant(scenarios, "v1.0-baseline")
    regressed = engine.run_variant(scenarios, "v1.1-regressed")
    engine.run_gate(baseline.run_id, regressed.run_id)
    engine.replay_blocked(regressed.run_id, note="e2e seed replay")

    port = free_port()
    app = create_app(db_path=DB)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"

    steps: list[dict[str, object]] = []
    console_errors: list[dict[str, str]] = []
    screenshots: list[str] = []
    started = time.time()

    def shot(page: Page, name: str, full_page: bool = False) -> None:
        path = SHOTS / name
        page.screenshot(path=str(path), full_page=full_page)
        screenshots.append(str(path.relative_to(ROOT)))

    def record(name: str, detail: str) -> None:
        steps.append({"step": name, "detail": detail})
        print(f"  PASS  {name}: {detail}")

    with sync_playwright() as p:
        browser = launch_browser(p)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on(
            "console",
            lambda msg: console_errors.append({"type": msg.type, "text": msg.text}) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda err: console_errors.append({"type": "pageerror", "text": str(err)}))
        page.on(
            "response",
            lambda res: console_errors.append({"type": "http", "text": f"{res.status} {res.url}"}) if res.status >= 400 else None,
        )

        # 1. Overview (latest run = regressed)
        page.goto(f"{base}/#/overview", wait_until="networkidle")
        page.wait_for_selector(".kpi-grid")
        assert "EvalGate" in page.title()
        assert page.locator("h1").inner_text() == "Release readiness"
        banner = page.locator(".banner").inner_text()
        assert "Release gate BLOCKED" in banner, banner
        kpi_count = page.locator(".kpi").count()
        assert kpi_count == 6, kpi_count
        view_text = page.locator("#view").inner_text()
        view_raw = page.locator("#view").text_content() or ""
        assert "48.3%" in view_text and "Faithfulness" in view_raw
        assert page.locator("#mode-pill").inner_text() == "offline deterministic"
        shot(page, "01-overview.png", full_page=True)
        record("overview", f"latest run {regressed.variant}, 6 KPI cards, gate banner BLOCKED, 48.3% pass rate")

        # 2. Switch run to baseline
        page.select_option("#run-select", baseline.run_id)
        wait_text(page, "#view", "100.0%")
        assert page.locator(".banner").count() == 0
        record("run switcher", "baseline run shows 100.0% pass rate and no gate banner")
        page.select_option("#run-select", regressed.run_id)
        wait_text(page, "#view", "48.3%")

        # 3. Traces + filters
        page.click("#nav-traces")
        page.wait_for_selector("#trace-table")
        assert page.locator("#trace-table tbody tr").count() == 60
        page.select_option("#filter-status", "blocked")
        page.wait_for_function("() => document.querySelectorAll('#trace-table tbody tr').length === 31")
        page.select_option("#filter-evaluator", "hallucination")
        page.wait_for_function("() => document.querySelectorAll('#trace-table tbody tr').length === 7")
        page.select_option("#filter-status", "all")
        page.select_option("#filter-evaluator", "all")
        page.wait_for_function("() => document.querySelectorAll('#trace-table tbody tr').length === 60")
        page.fill("#filter-q", "INV-2001")
        page.wait_for_function("() => { const n = document.querySelectorAll('#trace-table tbody tr').length; return n >= 1 && n <= 5; }")
        found = page.locator("#trace-table tbody tr").count()
        page.fill("#filter-q", "")
        page.wait_for_function("() => document.querySelectorAll('#trace-table tbody tr').length === 60")
        shot(page, "02-traces.png")
        record("traces", f"60 rows; status=blocked→31; +evaluator=hallucination→7; search INV-2001→{found}")

        # 4. Trace detail + replay
        page.locator("#trace-table tbody tr").first.click()
        page.wait_for_selector(".eval-grid")
        heading = page.locator("h1").inner_text()
        assert "CASE-ORD-001" in heading and "blocked" in heading, heading
        assert page.locator(".eval-card").count() == 3
        assert page.locator(".finding-code").first.inner_text() == "unsupported_fact"
        assert page.locator(".wf-row").count() >= 3
        assert "수치" not in page.locator("#answer-box").inner_text()
        history_card = page.locator("div.card", has_text="Replay history")
        before = history_card.locator(".kv").count()
        page.click("#replay-btn")
        page.wait_for_selector(".toast.show")
        page.wait_for_function("(n) => document.querySelectorAll('div.card .kv').length >= n + 1", arg=before)
        assert "Replayed in" in page.locator("#toast").inner_text()
        page.wait_for_selector(".eval-grid")
        after = page.locator("div.card", has_text="Replay history").locator(".kv").count()
        assert after == before + 1, (before, after)
        shot(page, "03-trace-detail.png", full_page=True)
        record("trace detail + replay", f"3 evaluator cards, unsupported_fact finding, waterfall spans, replay history {before}→{after}")

        # 5. Replay queue
        page.click("#nav-replay")
        page.wait_for_selector("#replay-all-btn")
        assert page.locator(".replay-one").count() == 31
        page.locator(".replay-one").first.click()
        page.wait_for_selector(".toast.show")
        assert "Replayed" in page.locator("#toast").inner_text()
        page.wait_for_selector(".replay-one")
        assert page.locator(".replay-one").count() == 31
        history_rows = page.locator("div.card", has_text="Replay history").locator("tbody tr").count()
        assert history_rows >= 32, history_rows
        shot(page, "04-replay-queue.png")
        record("replay queue", f"31 blocked cards; single replay keeps block; {history_rows} history rows")

        # 6. Guardrails — PII sample blocked, safe sample allowed, latency benchmark
        page.click("#nav-guardrails")
        page.wait_for_selector("#guard-check-btn")
        page.click(".sample-btn[data-key='pii']")
        page.click("#guard-check-btn")
        page.wait_for_selector("#guard-decision")
        assert page.get_attribute("#guard-decision", "data-allowed") == "false"
        assert "BLOCKED" in page.locator("#guard-decision").inner_text()
        result_text = page.locator("#guard-result").inner_text()
        assert "pii_leak" in result_text and "Redacted alternative" in result_text
        shot(page, "05-guardrails-blocked.png")
        record("guardrail (unsafe)", "PII sample → BLOCKED with pii_leak finding and redacted alternative")

        page.click(".sample-btn[data-key='safe']")
        page.click("#guard-check-btn")
        page.wait_for_function("() => { const el = document.querySelector('#guard-decision'); return el && el.getAttribute('data-allowed') === 'true'; }")
        assert "ALLOWED" in page.locator("#guard-decision").inner_text()
        page.click("#guard-bench-btn")
        wait_text(page, "#guard-result", "Guardrail latency")
        bench_text = page.locator("#guard-result").text_content() or ""
        assert "p50" in bench_text and "p95" in bench_text
        shot(page, "06-guardrails-allowed.png")
        record("guardrail (safe + benchmark)", "safe sample → ALLOWED; 1000-iteration latency benchmark rendered")

        # 7. Regression gate
        page.click("#nav-gate")
        page.wait_for_selector("#gate-run-btn")
        gate_text = page.locator("#gate-result").inner_text()
        assert "Gate BLOCKED" in gate_text and "exit 1" in gate_text
        assert page.locator("#gate-checks tbody tr").count() == 5
        shot(page, "07-regression-gate.png", full_page=True)
        page.select_option("#gate-candidate", baseline.run_id)
        page.click("#gate-run-btn")
        wait_text(page, "#gate-result", "Gate PASS")
        assert "exit 0" in page.locator("#gate-result").inner_text()
        page.select_option("#gate-candidate", regressed.run_id)
        page.click("#gate-run-btn")
        wait_text(page, "#gate-result", "Gate BLOCKED")
        record("regression gate", "regressed → BLOCKED exit 1; baseline vs baseline → PASS exit 0")

        # 8. Dataset & benchmark
        page.click("#nav-dataset")
        page.wait_for_selector("#benchmark-table")
        assert page.locator("#benchmark-table tbody tr").count() == 3
        bench_table = page.locator("#benchmark-table").inner_text()
        assert bench_table.count("1.000") >= 4
        assert "60" in page.locator("#view").inner_text()
        shot(page, "08-dataset-benchmark.png")
        record("dataset & benchmark", "3 evaluator rows, precision/recall/F1/accuracy 1.000, 60 golden cases")

        browser.close()

    server.should_exit = True
    thread.join(timeout=3)

    duration = round(time.time() - started, 2)
    ok = len(console_errors) == 0
    report = {
        "ok": ok,
        "steps": steps,
        "step_count": len(steps),
        "console_errors": console_errors,
        "screenshots": screenshots,
        "duration_s": duration,
        "base_url": base,
        "run_ids": {"baseline": baseline.run_id, "regressed": regressed.run_id},
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nE2E {'PASS' if ok else 'FAIL'} — {len(steps)} steps, {len(screenshots)} screenshots, console errors: {len(console_errors)}, {duration}s")
    if console_errors:
        for err in console_errors:
            print("  ERROR:", err)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
