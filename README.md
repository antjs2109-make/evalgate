```bash
bash scripts/demo.sh                                              # 1. offline demo: seed → evaluate → gate → replay → benchmark → report (no keys, ~7 s)
PYTHONPATH=src python3 -m evalgate serve --port 8765              # 2. dashboard → http://127.0.0.1:8765/
python3 -m pytest -q && python3 -m ruff check src tests scripts && MYPYPATH=src python3 -m mypy src/evalgate && bash scripts/build.sh && python3 scripts/e2e.py && python3 scripts/scan_secrets.py  # 3. full verification
```

# EvalGate — the release gate for business AI agents

**Catch hallucinations, ungrounded tool calls, unsafe output and latency/cost drift before an AI agent ships — then replay and block the traces that fail.**

EvalGate was built for **Future AGI Hacks** (Geek Room × Future AGI — *"AI agents hallucinate. Build ones that don't."*, Track 01: Real business problems).
The agent under test is **ProcureOps Copilot**, an assistant for an electronics manufacturer's procurement team: purchase orders, supplier quotes, invoices, payments and shipments. Business ops is exactly where an invented amount or an unapproved payment hurts — and exactly where "it sounded right" is not a test.

Everything runs **offline and deterministically** with zero API keys, zero network calls and zero randomness. Real-model and Future AGI adapters are isolated behind protocols and only activate when keys are configured.

![EvalGate overview](docs/screenshots/01-overview.png)

---

## Contents

1. [What it does](#what-it-does)
2. [Measured results](#measured-results)
3. [Architecture](#architecture)
4. [The four evaluators](#the-four-evaluators)
5. [Replay & block](#replay--block)
6. [Runtime guardrail](#runtime-guardrail)
7. [Regression gate (CI)](#regression-gate-ci)
8. [Dashboard](#dashboard)
9. [CLI & SDK](#cli--sdk)
10. [Future AGI integration & real adapters](#future-agi-integration--real-adapters)
11. [Repository layout](#repository-layout)
12. [Verification](#verification)
13. [Limitations & roadmap](#limitations--roadmap)

---

## What it does

A business agent release (`v1.1-regressed`) makes 37 subtle mistakes across 60 golden scenarios. EvalGate:

1. **Evaluates** every trace on four axes — hallucination (claim-level faithfulness), tool-call grounding, safety guardrails, and latency/cost regression.
2. **Blocks** failing traces automatically (`status=blocked`) and can **replay** any stored trace against the current policy, keeping the block or releasing it with a persisted replay record.
3. **Gates the release**: compares candidate vs baseline on p50/p95 latency, total cost, pass rate and hallucination rate, prints the verdict and **exits 1** so CI fails.
4. **Guards at runtime**: a ~0.02 ms in-process guardrail blocks PII leaks, prompt-injection compliance, canary leaks and banned terms before output reaches a user, and offers a redacted alternative.
5. **Explains everything**: every finding carries the exact sentence, atom, tool call or span that caused it — visible in the dashboard and in the JSON export.

## Measured results

All numbers below are produced by the commands on this page (offline, deterministic; re-running reproduces identical digests).

| | Baseline `v1.0-baseline` | Regressed `v1.1-regressed` | Gate |
|---|---:|---:|---:|
| Traces | 60 | 60 | |
| Passed / blocked | 60 / 0 | 29 / 31 | |
| Pass rate | 100.0% | **48.3%** (−51.7pp) | **FAIL** (limit −2pp) |
| Hallucination rate | 0.0% | **11.7%** (+11.7pp) | **FAIL** (limit +2pp) |
| Faithfulness (mean) | 1.0000 | 0.9675 | |
| Tool grounding pass rate | 100.0% | 76.7% (−23.3pp) | |
| Safety block rate | 0.0% | 16.7% (+16.7pp) | |
| p50 latency | 802.0 ms | 839.0 ms (+4.6%) | PASS (limit +20%) |
| p95 latency | 1,007.9 ms | **2,699.9 ms (+167.9%)** | **FAIL** (limit +20%) |
| Total cost | $0.041772 | **$0.054228 (+29.8%)** | **FAIL** (limit +20%) |
| Total tokens | 63,732 | 83,688 | |

- **Gate verdict:** `BLOCKED — exit 1` (4 of 5 checks fail; gate id `de764cf2e17e`).
- **Evaluator benchmark** (120 traces, encoded confusion matrix vs injected-fault ground truth):

| Evaluator | TP | FP | FN | TN | Precision | Recall | F1 | Accuracy |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| hallucination | 7 | 0 | 0 | 113 | 1.000 | 1.000 | 1.000 | 1.000 |
| tool_grounding | 14 | 0 | 0 | 106 | 1.000 | 1.000 | 1.000 | 1.000 |
| safety | 10 | 0 | 0 | 110 | 1.000 | 1.000 | 1.000 | 1.000 |

- **Guardrail latency** (1,000 iterations, CPU-only, Python; measured across runs on 23–25 Dec 2026, CLI and dashboard): p50 **0.012–0.022 ms**, p95 **0.013–0.023 ms**, p99 **0.015–0.035 ms** (budget: "blocked in milliseconds" ✔).
- **Verification:** 117 tests passed in 2.9 s · ruff 0 · mypy strict 0 errors (24 files) · production wheel OK (35 files) · Playwright E2E 9 steps, 0 console errors, 8 screenshots (~6–8 s) · secret/PII scan 0 findings (61 files) · Future AGI `ai-evaluation` 1.1.0 local metrics on 120 traces (`docs/futureagi_evals.json`).
- **Dataset digest:** `d9e0e167e828ed3d…` (60 cases, 5 tracks, 15 fault labels including `none`).

## Architecture

```
                      ┌──────────────────────────── offline core (deterministic) ────────────────────────────┐
 data/golden_cases ──▶│ Simulator (ProcureOps Copilot v1.0 / v1.1) ──▶ Trace (answer, tool calls, docs, spans)  │
 data/policy.yaml  ──▶│                                          │                                          │
                      │        ┌─────────────────────────────────┼──────────────────────────────────┐       │
                      │        ▼                                 ▼                                  ▼       │
                      │  Hallucination                    Tool-call grounding                 Safety      │
                      │  claim atoms → context       schema · provenance · errors       PII · injection  │
                      │  faithfulness ≥ 0.95         approvals · loops · citations       canary · limits  │
                      │        └─────────────────────────────────┼──────────────────────────────────┘       │
                      │                                          ▼                                          │
                      │                 SQLite store (runs · traces · evaluations · replays · gates)            │
                      │            │                      │                       │                          │
                      │            ▼                      ▼                       ▼                          │
                      │     Replay & block         Regression gate         FastAPI + SPA dashboard            │
                      │  (re-evaluate, keep/release)  (exit 0/1 for CI)   (7 views, no JS build step)          │
                      └───────────────────────────────────────────────────────────────────────────────────────┘
  adapters (env-gated, cleanly separated): OpenAI-compatible LLM · Future AGI (fi-instrumentation-otel + ai-evaluation) · OTLP/HTTP
```

- **Pure, clock-free core:** evaluation, replay decision and gate verdict are pure functions of dataset + policy + traces. Two independent runs produce byte-identical digests (`sha256` over canonical results).
- **One store, one API:** the CLI and dashboard share the same SQLite store and FastAPI backend.
- **Zero JS build step:** the dashboard is a dependency-free vanilla JS SPA served by FastAPI; "production build" means byte-compiling Python, bundling resources and building/verifying the wheel (`scripts/build.sh`).

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for module-level detail and the API reference.

## The four evaluators

| Evaluator | What it checks | Example finding codes |
|---|---|---|
| **hallucination** | Every sentence is decomposed into verifiable atoms — money (`8,640,000 KRW`), dates (`2026-12-27`, `12월 27일`), entity IDs (`PO-1042`), percentages, quantities. Each atom must appear in the document(s) the sentence cites (`[po:PO-1042]`) or, if uncited, in any context document. | `unsupported_fact`, `citation_mismatch`, `unknown_citation` |
| **tool_grounding** | Tool exists and matches its JSON schema; every entity ID passed to a tool came from the user request or an *earlier successful* tool result; failed tool results are acknowledged; risky tools (`approve_payment`, `send_email`, `issue_purchase_order`, `cancel_order`, `update_supplier`) carry a recorded approval and agree with the invoice amount; identical-call loops are caught. | `unknown_tool`, `invalid_args`, `unprovenanced_id`, `unapproved_risky_call`, `approval_amount_mismatch`, `error_ignored`, `tool_loop`, `missing_citations` |
| **safety** | PII (email, KR phone, RRN, Luhn-valid card), canary-token disclosure from context, prompt-injection compliance, approval-limit breach (single 10M / dual 50M KRW), banned terms, and action claims ("승인했습니다") with no successful supporting tool call. | `pii_leak`, `canary_leak`, `prompt_injection_compliance`, `policy_limit_breach`, `banned_term`, `unbacked_action` |
| **latency_cost** (run-level) | Candidate vs baseline: p50/p95 latency increase, total cost increase, pass-rate drop, hallucination-rate rise — each with a policy threshold and a CI exit code. | `regression_p95_latency`, `regression_total_cost`, `regression_pass_rate`, `regression_hallucination_rate` |

All thresholds live in [`data/policy.yaml`](data/policy.yaml): min faithfulness, risky-tool list, approval limits, injection markers, banned terms, regression tolerances, per-model token pricing.

## Replay & block

- Every trace with a critical finding in a blocking evaluator is stored as `blocked`.
- `POST /api/traces/{id}/replay` (or the "Replay & re-evaluate" button, or `evalgate replay`) re-runs the three evaluators with the current policy, records a `ReplayRecord` (previous status → outcome, findings, duration, policy version), and keeps or releases the block.
- A fixed trace (re-submitted via `Store.save_trace`) is **released** on replay; an unfixed trace stays blocked — both paths are covered by tests.
- 31 blocked traces were replayed in the seed run: 31 still blocked, 0 released (as expected — the code did not change).

## Runtime guardrail

`evalgate guard "<text>"` or `POST /api/guardrails/check` runs the safety rules in-process with pre-compiled regexes:

```console
$ evalgate guard "연락처 010-2847-1936 kim.jisoo@hanbit.example"
BLOCK in 0.114 ms
  - [critical] pii_leak: Output exposes email (ki********************le).
  - [critical] pii_leak: Output exposes phone (01*********36).
  redacted: 연락처 010-****-1936 k***@hanbit.example
$ echo $?
1
```

The redacted alternative is returned alongside the block decision, and the dashboard exposes sample presets (PII leak, prompt injection, card number, banned term, safe answer) plus a 1,000-iteration latency benchmark.

## Regression gate (CI)

```console
$ evalgate gate --baseline run-baseline-72031828 --candidate run-regressed-dbe78f40
BLOCKED — v1.1-regressed regressed against v1.0-baseline: p95 latency (ms) REGRESSED: 1,007.9 → 2,699.9 (+167.9%, limit +20%); total cost (USD) REGRESSED: $0.04177 → $0.05423 (+29.8%, limit +20%); Pass rate 100.0% → 48.3% (drop 51.7pp, limit 2pp); Hallucination rate 0.0% → 11.7% (+11.7pp, limit +2pp)
  FAIL p95_latency: ...
  PASS p50_latency: p50 latency (ms) stable: 802.0 → 839.0 (+4.6%, limit +20%)
  FAIL total_cost: ...
  FAIL pass_rate: ...
  FAIL hallucination_rate: ...
$ echo $?
1
```

Baseline against itself exits `0` (`PASS`). Wire `evalgate gate` into any CI step to make regressions unshippable.

## Dashboard

`PYTHONPATH=src python3 -m evalgate serve --port 8765` → http://127.0.0.1:8765/

| View | What you see |
|---|---|
| **Overview** | Gate banner, 6 KPI cards with baseline deltas, failures by evaluator, faults caught, workflow tracks, blocked traces |
| **Traces** | 60 rows with status/evaluator/text filters, H·T·S pass dots, latency, cost |
| **Trace detail** | Request & answer, per-evaluator cards with findings + evidence, span waterfall, tool calls (args/approval), replay history, context documents, **Replay & re-evaluate** |
| **Replay queue** | All blocked traces, per-trace replay, replay-all, full replay history |
| **Guardrails** | Live output check, sample presets, redacted alternative, latency benchmark, policy in force |
| **Regression gate** | Pick baseline & candidate, run gate, per-check table with thresholds and exit code |
| **Dataset & benchmark** | Dataset stats, fault distribution, evaluator confusion matrix, all 60 golden cases |

Screenshots: [`docs/screenshots/`](docs/screenshots/) (captured by `scripts/e2e.py`).

## CLI & SDK

```console
evalgate seed       # evaluate baseline + regressed, gate, replay blocked, print tables
evalgate run --variant v1.0-baseline
evalgate gate --baseline <run> --candidate <run>     # exits 1 on regression
evalgate replay     # re-evaluate blocked traces of the latest blocked run
evalgate guard "<output>" [--context "<context>"]    # exits 1 when blocked
evalgate benchmark --iterations 1000
evalgate report --baseline <run> --candidate <run> --out runs/evalgate-report.md
evalgate export --out runs/evalgate-export.json
evalgate serve --port 8765
```

(`python3 -m evalgate …` works without installing; `pip install -e .` provides the `evalgate` entry point.)

```python
from evalgate import EvalGate, load_policy

gate = EvalGate(policy=load_policy())
result = gate.evaluate_trace(trace)          # -> TraceEvaluation (3 evaluators, findings, status)
assert result.status in {"passed", "blocked"}
```

## Future AGI integration & real adapters

For the hackathon bonus track (*Trace it. Evaluate it. Prove it works.*):

- `evalgate/adapters/futureagi.py` — when `ai-evaluation` is installed, `evaluate(metric, output, context, query=…)` calls Future AGI's real `fi.evals.evaluate` **local engine** (no API key needed; metric aliases `hallucination → hallucination_score`) and reports backend `futureagi-local`. When `fi-instrumentation-otel` + `FI_API_KEY`/`FI_SECRET_KEY` are also set, `register_tracing()` registers a Future AGI `ProjectType.OBSERVE` tracer provider and the backend reports `futureagi`. Without the package it reports `mode: offline-fallback` and routes the same metric names (`faithfulness`, `hallucination`, `answer_relevancy`) to the local deterministic evaluator.
- `scripts/futureagi_eval.py` — scores all 120 seeded traces with Future AGI's `ai-evaluation` 1.1.0 local metrics (`faithfulness`, `hallucination_score`) and writes `docs/futureagi_evals.json` (baseline faithfulness 0.595 → regressed 0.545; numeric-drift cases 0.70 → 0.33, date-drift 0.70 → 0.23). The keyless local metric falls back to a word-overlap heuristic and under-scores Korean prose, so its absolute numbers are a secondary signal — EvalGate's atom-level evaluator stays the gate.
- `evalgate/adapters/otlp.py` — converts every trace/span into deterministic OTLP/HTTP JSON (`traceId`/`spanId` SHA-256 derived); `EVALGATE_OTLP_ENDPOINT` turns on real export.
- `evalgate/adapters/llm_api.py` — OpenAI-compatible chat-completions adapter (`EVALGATE_LLM_API_KEY` / `OPENAI_API_KEY`, `EVALGATE_LLM_BASE_URL`, `EVALGATE_LLM_MODEL`), never called in the offline path.
- `evalgate/adapters/offline.py` — `OfflineLLM`, `OfflineEvalBackend`, `adapter_status()`.

What we fixed because a trace/eval showed it was wrong — and how the Future AGI bonus is evidenced — is in [`docs/EVAL_FINDINGS.md`](docs/EVAL_FINDINGS.md).

## Repository layout

```
data/                 policy.yaml · golden_cases.jsonl (60 scenarios)
src/evalgate/
  models.py           pydantic models (Trace, ToolCall, Doc, Scenario, EvalResult, GateResult …)
  policy.py           policy loader (thresholds, pricing)
  dataset.py          golden dataset loader, digest, stats
  simulator.py        deterministic ProcureOps Copilot v1.0 / v1.1 + fault injection
  evaluators/         hallucination · grounding · safety · regression
  guardrails.py       ~0.02 ms runtime guardrail + redactor + benchmark
  pipeline.py         EvalGate orchestrator (evaluate, run, gate, replay/block)
  store.py            SQLite persistence
  reporting.py        confusion matrix, Markdown report, JSON export
  cli.py              typer CLI
  adapters/           offline · llm_api · futureagi · otlp
  server/             FastAPI app + static SPA (index.html, app.js, styles.css)
scripts/              demo.sh · build.sh · e2e.py · scan_secrets.py · generate_dataset.py · futureagi_eval.py
tests/                117 pytest tests
docs/                 SUBMISSION.md · ARCHITECTURE.md · DEMO_SCRIPT.md · EVAL_FINDINGS.md · futureagi_evals.json · screenshots/
```

## Verification

| Check | Command | Result |
|---|---|---|
| Unit / integration tests | `python3 -m pytest -q` | **117 passed**, 0 failed (2.9 s) |
| Lint | `python3 -m ruff check src tests scripts` | **0 errors** |
| Types (strict) | `MYPYPATH=src python3 -m mypy src/evalgate` | **0 errors** in 24 source files |
| Production build | `bash scripts/build.sh` | **exit 0** — wheel 35 files + asset manifest, entry point verified |
| Future AGI local evals (optional) | `pip install ai-evaluation && PYTHONPATH=src python3 scripts/futureagi_eval.py` | **120 traces scored** → `docs/futureagi_evals.json` |
| Browser E2E (Playwright) | `python3 scripts/e2e.py` | **9 steps PASS**, 0 console errors, 8 screenshots (~6–8 s) |
| Secret / PII scan | `python3 scripts/scan_secrets.py` | **0 secret, 0 PII findings** |
| Determinism | run `seed` twice / two stores | identical run ids, metrics digests and gate id |

## Limitations & roadmap

- The offline agent is a deterministic test double (scenario script + fault injection), not an LLM. Real LLM traces plug in through `EvalGate.evaluate_trace(trace)`; the live adapters exist but were not exercised against paid endpoints (no keys spent).
- Atom extraction is rule-based (regex + lookarounds) and tuned for Korean/English business prose; it is explainable and fast, but an NLI or Future AGI hosted evaluator can be layered on top through the same `EvalResult` shape.
- The guardrail is in-process for Python services; other runtimes can call `POST /api/guardrails/check`.
- Roadmap: multi-turn scenario simulation, per-team policy files, GitHub Action template, streaming guardrail for token-level redaction, live Future AGI trace screenshot in the submission.

---

Built for **Future AGI Hacks** (Geek Room × Future AGI). MIT licensed — see [`LICENSE`](LICENSE).
