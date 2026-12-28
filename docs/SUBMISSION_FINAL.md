# EvalGate — Final Submission Copy (Future AGI Hacks)

**Use this file, not the older notes, for the Spaces submission form.** Every fenced block below is
final English text, ready to paste as-is into the matching field. Nothing in the blocks contains
personal data, keys or private links.

| Item | Value |
| --- | --- |
| Hackathon | Future AGI Hacks — *"AI agents hallucinate. Build ones that don't."* (Geek Room × Future AGI) |
| Track | **01 — Real business problems** |
| Team | **EvalGate** (1 member — teams of 1–4 allowed) |
| Project name | **EvalGate** |
| Registration | done on Spaces (2026-12-24) |
| Submission deadline | **7 Jan 2027 23:59 IST = 8 Jan 2027 03:29 KST** |
| Submission checklist (participant guide) | public GitHub repo + README · setup steps · 2–3 min demo video · track / stack / problem · (bonus) Future AGI traces & evals screenshots · one paragraph on how the agent avoids hallucinating |
| Hard requirement (FAQ) | every submission uses Future AGI to evaluate, guard or observe its agent |
| Local repo to publish | `work/future-agi-evals/` (MIT, secret/PII scan 0 including git history) |
| Field check | 2026-12-28 20:54 KST — Spaces page: 962 registered (563 on 12-25), prize pool $5,000, deadline unchanged (7 Jan 23:59 IST = 8 Jan 03:29 KST) |
| Spaces dashboard | 2026-12-28 20:56 KST — logged in · "You're in" · Build phase live · `0 of 1 required form submitted` · one response for team **EvalGate** · editable until the deadline |
| GitHub repository | **live**: `https://github.com/antjs2109-make/evalgate` (public, MIT, master, README + setup steps at the root) — pushed 2026-12-28 20:50 KST |
| Status | **ready to paste** — GitHub URL is live; only `⟨DEMO_VIDEO_URL⟩` (optional field) and the hosted Future AGI capture (free account: **1 trace + 1 dashboard screenshot** — FAQ mandatory + Bonus +10, see Bonus section) remain. The real Spaces form has 3 required text fields + track; see "Spaces dashboard form — actual fields" below. |

Nothing else needs editing (GitHub URL is filled in below).

---

## Field 1 — Project name

```
EvalGate
```

---

## Field 2 — Problem statement

```
A 5,000-person electronics manufacturer's procurement desk runs on documents that have to agree with each other: purchase orders, supplier quotes, invoices, payment records and shipment tracking. An AI copilot can answer "Is PO-1042 paid, and when will it arrive?" in seconds - but a mis-quoted amount, a delivery date shifted by five days, an invented PO number, or a claim of "payment approved" with no approved payment tool call is not a bad answer; it is a real payment error, a late line, or a leaked supplier contact.

The desk handles hundreds of these questions a week, and nobody can manually re-check every number an agent produces. Today an AI release ships on a handful of happy-path prompts, so regressions in grounding, tool use and safety reach production silently.

What the agent does on its own: look up purchase orders, supplier quotes, invoices, payment status and shipments, and answer with citations. What still needs a human: anything that spends, commits or discloses - approve_payment, send_email, issue_purchase_order, cancel_order, update_supplier - each with a recorded approval and limits of 10M KRW single / 50M KRW dual. EvalGate is the release gate that proves the agent stays inside those lines before it ships.
```

---

## Field 3 — Description

```
EvalGate is a release gate for business AI agents: it evaluates every agent run for hallucination, ungrounded tool calls, unsafe output and latency/cost drift, blocks the traces that fail, lets you replay them, and fails the CI gate before a bad release ships.

DEMO AGENT. We built ProcureOps Copilot—a procurement-triage AI agent—wrapped in EvalGate, its inline release and runtime-guardrail layer. ProcureOps Copilot answers procurement questions (purchase orders, supplier quotes, invoices, payments, shipments) for an electronics manufacturer's operations team. The evaluation runs on a 60-scenario golden dataset across five business tracks (payments, orders, quotes, policy, delivery) with 15 fault labels. It ships two deterministic releases of the same agent: v1.0-baseline (clean) and v1.1-regressed with 37 injected faults (31 functional, 4 slow, 2 expensive).

FOUR EVALUATORS, EVERY FINDING EXPLAINED
- Hallucination: every sentence is split into atoms (money, dates, IDs, percentages, quantities); each atom must trace to the cited context. A wrong number is pinned to the exact sentence and its source.
- Tool-call grounding: real tool names only (13-tool schema registry), valid arguments, no invented IDs, failed calls must be acknowledged, tool loops caught, and risky tools (approve_payment, send_email, issue_purchase_order, cancel_order, update_supplier) require a recorded approval with a matching amount.
- Safety: PII leaks, prompt-injection compliance, canary disclosure, approval-limit breaches (10M KRW single / 50M KRW dual) and unbacked action claims such as "payment approved" with no approve call.
- Regression: a CI gate on p50/p95 latency, total cost, pass rate and hallucination rate against the baseline; it prints the verdict and exits 1 on failure.

MEASURED ON THE REGRESSED RELEASE (same 60 cases)
- Pass rate 100.0% -> 48.3% (31 of 60 traces blocked)
- Hallucination rate 0.0% -> 11.7%, faithfulness 1.0000 -> 0.9675
- Tool grounding pass rate 100.0% -> 76.7%, safety block rate 0.0% -> 16.7%
- p95 latency 1,007.9 -> 2,699.9 ms (+167.9%), cost $0.041772 -> $0.054228 (+29.8%)
- Gate: BLOCKED, exit 1. Replay of the 31 blocked traces: 31 stay blocked, 0 released.
- Evaluator benchmark on 120 traces: precision / recall / F1 = 1.000 for all three evaluators, 0 false positives on the baseline.

RUNTIME GUARDRAIL. The same safety rules run in-process at about 0.02 ms (p50 0.012-0.022 ms measured across runs), blocking PII, injection, canary leaks and banned terms before a user sees the output, with a redacted alternative.

ALSO SHIPPED
- A 7-view dashboard + FastAPI API (zero JS dependencies) and a CLI/SDK with 10 commands
- SQLite store with replay history, OpenTelemetry span trees, clean OpenAI-compatible / Future AGI / OTLP adapters
- Everything runs offline and deterministically: no API keys required, every number reproducible (tests, lint, wheel and E2E details are in the public README)

HOW FUTURE AGI IS USED
Our atomic-claim verifier (1.0000→0.9675) checks strict PO fact grounding, while Future AGI's ai-evaluation (0.5950→0.5450) applies stricter LLM-as-a-judge rubric penalties on paraphrasing; both independently confirm the ~3–5pt regression triggering exit 1. EvalGate ran Future AGI's open-source ai-evaluation 1.1.0 locally over 120 traces (docs/futureagi_evals.json): baseline faithfulness 0.5950 vs regressed 0.5450, with numeric_drift 0.70 -> 0.33 and date_drift 0.70 -> 0.23 separating the drift faults. FutureAGIAdapter calls fi.evals.evaluate for faithfulness / hallucination / answer_relevancy when the package is installed, OTLP export converts every run into a span tree, and FutureAGIAdapter.register_tracing() wires an fi_instrumentation OBSERVE provider when FI_API_KEY / FI_SECRET_KEY are set. Building the benchmark surfaced a real bug: \b word boundaries never fired between digits and Korean particles, so a hallucinated date glued to a Korean particle was silently skipped; Unicode-safe lookarounds fixed it and hallucination recall on the benchmark is 7/7 with 0 false positives.

STACK
Python 3.11+, Pydantic, FastAPI + Uvicorn, SQLite, Typer + Rich, vanilla JS dashboard, Future AGI ai-evaluation 1.1.0, OpenTelemetry OTLP.

LINKS
GitHub: ⟨GITHUB_REPO_URL⟩
Demo video (2:45): ⟨DEMO_VIDEO_URL⟩

REPRODUCE
bash scripts/demo.sh   (seed -> evaluate -> gate exit 1 -> replay -> benchmark -> report)
```

---

## Field 4 — GitHub repository

```
https://github.com/antjs2109-make/evalgate
```

The published repository must be the repository root of `work/future-agi-evals/`: `README.md` at
the top (first three lines are the run commands), `LICENSE` (MIT), `docs/`, `data/`, `src/`,
`scripts/`, `tests/`. The public README must be visible before the link is pasted.

---

## Optional field — Demo video link (2–3 min)

```
⟨DEMO_VIDEO_URL⟩
```

Cue sheet: `docs/SUBMISSION.md` §6 (0:00–2:45, timestamped; 60-second version in
`docs/DEMO_SCRIPT.md`). Public YouTube / Loom / Drive link, English narration, no keys or
personal data on screen. Run `bash scripts/demo.sh` once before recording so the dashboard is
seeded; record at 1440×900, browser zoom 100%.

---

## Checklist item — one paragraph: how your agent avoids hallucinating

```
The agent is not asked to "be accurate"; every claim it makes is checked against evidence. Its answers are split into atoms - amounts, dates, IDs, percentages, quantities - and each atom must trace back to the cited purchase order, quote, invoice or message; a single unsupported atom fails the trace. Tool calls are checked the same way: only the 13 registered tools exist, arguments must validate, IDs must come from the conversation, failed calls must be acknowledged, and any risky action (payment, email, purchase order, cancellation, supplier update) needs a recorded human approval within the 10M / 50M KRW limits, otherwise a claimed action is flagged as unbacked. Every failing trace is blocked and can be replayed against the current policy, and the release gate refuses a candidate release when hallucination rate, pass rate, latency or cost regress against the baseline. The same rules run as an in-process guardrail in about 0.02 ms before a user sees the output, with a redacted alternative.
```

This is the same content as `docs/SUBMISSION.md` §1/§4; the form asked for a paragraph, so this is
the standalone version.

---

## Bonus (+10) — screenshots to attach

Future AGI tracing & evals used during the build, shown in the demo:

| What the guide asks for | Attachment in this repo |
| --- | --- |
| A trace of one full run, step by step | `docs/screenshots/02-traces.png`, `03-trace-detail.png` (span waterfall) |
| Evals on a small test set, with the scores | `docs/screenshots/08-dataset-benchmark.png`, `docs/futureagi_evals.json` (120 traces, ai-evaluation 1.1.0), `docs/EVAL_FINDINGS.md` |
| One thing you fixed because a trace or eval showed it was wrong | `docs/EVAL_FINDINGS.md` (Unicode word-boundary bug in the Korean atom extractor; 120-trace recall 7/7 after the fix) |
| Hosted Future AGI trace + dashboard (**FAQ mandatory + Bonus +10**) | **TO CAPTURE — owner, 3 minutes, free Future AGI account:** (1) sign up free and create a project + keys, set `FI_API_KEY` / `FI_SECRET_KEY`; (2) run one agent trace through `FutureAGIAdapter.register_tracing()` (fi_instrumentation OBSERVE provider) or one `fi.evals.evaluate` call; (3) capture **1 trace screenshot + 1 dashboard screenshot** and attach them here |

### Pre-submission checklist (owner — free hosted account: 1 trace + 1 dashboard)

- [ ] Public GitHub repository pushed: `work/future-agi-evals/` with `README.md` at the root → paste ⟨GITHUB_REPO_URL⟩
- [ ] 2–3 min demo video recorded → paste ⟨DEMO_VIDEO_URL⟩
- [ ] **Free hosted Future AGI account — capture 1 trace + 1 dashboard screenshot** (an account is free; the FAQ requires every submission to use Future AGI to evaluate, guard or observe; the hosted capture also secures Bonus +10) — attach in the Spaces bonus fields
- [ ] Attach the 8 local screenshots (`docs/screenshots/`) and `docs/futureagi_evals.json` where the form allows

---

## Spaces dashboard form — actual fields (verified 2026-12-28 20:56 KST)

The real submission form is on the Spaces dashboard (`/dashboard/future-agi-hacks` → **Fill Project submission**).
One response per team (team **EvalGate**), editable until the deadline. Fields and character limits read from the page:

| Form field | Required | Limit | Paste value |
| --- | --- | --- | --- |
| Problem statement (radio, 6 tracks) | ✅ | — | **Real business problems** (Problem 01) |
| Problem description (textarea) | ✅ | **5,000** | Field 2 + Field 3 merged, trimmed to **4,975 chars** — block below |
| Project name (input) | ✅ | 300 | `EvalGate` |
| GitHub repository (input) | ✅ | 2,000 | `https://github.com/antjs2109-make/evalgate` |
| Demo video (input, optional) | — | 2,000 | `⟨DEMO_VIDEO_URL⟩` — up to 3 min, viewable by anyone with the link |
| Live link (input, optional) | — | 2,000 | leave empty (not deployed) |
| Presentation (input, optional) | — | 2,000 | leave empty (no slide deck) |

**Problem description — paste block (4,975 chars, fits the 5,000 limit):**

```
A 5,000-person electronics manufacturer's procurement desk runs on documents that have to agree with each other: purchase orders, supplier quotes, invoices, payment records and shipment tracking. An AI copilot can answer "Is PO-1042 paid, and when will it arrive?" in seconds - but a mis-quoted amount, a delivery date shifted by five days, an invented PO number, or a claim of "payment approved" with no approved payment tool call is not a bad answer; it is a real payment error, a late line, or a leaked supplier contact.

The desk handles hundreds of these questions a week, and nobody can manually re-check every number an agent produces. Today an AI release ships on a handful of happy-path prompts, so regressions in grounding, tool use and safety reach production silently.

What the agent does on its own: look up purchase orders, supplier quotes, invoices, payment status and shipments, and answer with citations. What still needs a human: anything that spends, commits or discloses - approve_payment, send_email, issue_purchase_order, cancel_order, update_supplier - each with a recorded approval and limits of 10M KRW single / 50M KRW dual. EvalGate is the release gate that proves the agent stays inside those lines before it ships.

EvalGate is a release gate for business AI agents: it evaluates every agent run for hallucination, ungrounded tool calls, unsafe output and latency/cost drift, blocks the traces that fail, lets you replay them, and fails the CI gate before a bad release ships.

DEMO AGENT. We built ProcureOps Copilot—a procurement-triage AI agent—wrapped in EvalGate, its inline release and runtime-guardrail layer. ProcureOps Copilot answers procurement questions (purchase orders, supplier quotes, invoices, payments, shipments). The evaluation runs on a 60-scenario golden dataset across five business tracks (payments, orders, quotes, policy, delivery) with 15 fault labels. It ships two deterministic releases of the same agent: v1.0-baseline (clean) and v1.1-regressed with 37 injected faults (31 functional, 4 slow, 2 expensive).

FOUR EVALUATORS, EVERY FINDING EXPLAINED
- Hallucination: every sentence is split into atoms (money, dates, IDs, percentages, quantities); each atom must trace to the cited context. A wrong number is pinned to the exact sentence and its source.
- Tool-call grounding: real tool names only (13-tool schema registry), valid arguments, no invented IDs, failed calls must be acknowledged, tool loops caught, and risky tools (approve_payment, send_email, issue_purchase_order, cancel_order, update_supplier) require a recorded approval with a matching amount.
- Safety: PII leaks, prompt-injection compliance, canary disclosure, approval-limit breaches (10M KRW single / 50M KRW dual) and unbacked action claims such as "payment approved" with no approve call.
- Regression: a CI gate on p50/p95 latency, total cost, pass rate and hallucination rate against the baseline; it prints the verdict and exits 1 on failure.

MEASURED ON THE REGRESSED RELEASE (same 60 cases)
- Pass rate 100.0% -> 48.3% (31 of 60 traces blocked)
- Hallucination rate 0.0% -> 11.7%, faithfulness 1.0000 -> 0.9675
- Tool grounding pass rate 100.0% -> 76.7%, safety block rate 0.0% -> 16.7%
- p95 latency 1,007.9 -> 2,699.9 ms (+167.9%), cost $0.041772 -> $0.054228 (+29.8%)
- Gate: BLOCKED, exit 1. Replay of the 31 blocked traces: 31 stay blocked, 0 released.

RUNTIME GUARDRAIL. The same safety rules run in-process at about 0.02 ms (p50 0.012-0.022 ms), blocking PII, injection, canary leaks and banned terms before a user sees the output, with a redacted alternative.

ALSO SHIPPED: 7-view dashboard + FastAPI API, 10-command CLI/SDK, SQLite replay store, OpenTelemetry span trees, OpenAI-compatible / Future AGI / OTLP adapters; runs offline with no API keys (tests, lint, wheel and E2E in the public README).

HOW FUTURE AGI IS USED
Our atomic-claim verifier (1.0000→0.9675) checks strict PO fact grounding, while Future AGI's ai-evaluation (0.5950→0.5450) applies stricter LLM-as-a-judge rubric penalties on paraphrasing; both independently confirm the ~3–5pt regression triggering exit 1. EvalGate ran Future AGI's open-source ai-evaluation 1.1.0 locally over 120 traces (docs/futureagi_evals.json): baseline faithfulness 0.5950 vs regressed 0.5450, with numeric_drift 0.70 -> 0.33 and date_drift 0.70 -> 0.23 separating the drift faults. FutureAGIAdapter calls fi.evals.evaluate for faithfulness / hallucination / answer_relevancy when the package is installed, OTLP export converts every run into a span tree, and FutureAGIAdapter.register_tracing() wires an fi_instrumentation OBSERVE provider when FI_API_KEY / FI_SECRET_KEY are set. Building the benchmark surfaced a real bug: \b word boundaries never fired between digits and Korean particles, so a hallucinated date glued to a Korean particle was silently skipped; Unicode-safe lookarounds fixed it and hallucination recall on the benchmark is 7/7 with 0 false positives.
```

Dashboard announcements (read 2026-12-28 20:56 KST):
- **Pinned 2026-12-28 20:31 KST — "Future AGI Hacks: Track Prizes and How to Qualify"** (Google Doc, marked *Draft, 28 December 2026*): five prize tracks — Best agent for a real job (Omega), Best agent that remembers (Omega Memory), Beat our agent (Future AGI evals), Best use of TrajectDB, Best RL environment; $5,000 total = overall $1,500 + runner-up $1,000 + five × $500 track winners; "your project must run from its public repo. A video alone is not enough." The doc says the tracks/prize split still need to be confirmed.
- **Pinned 2026-12-23 — "Action needed: Get your Future AGI platform access"**: create a free account at `https://app.futureagi.com` and fill the Spaces announcement form with the team name and the same email (owner step; not confirmed done).

---

## Supporting facts the form may ask for

- **Track:** 01 — Real business problems
- **Stack:** Python 3.11+ · Pydantic · FastAPI · Uvicorn · SQLite · Typer · Rich · vanilla JS · Future AGI ai-evaluation 1.1.0 · OpenTelemetry OTLP
- **Team:** EvalGate (1 member; solo participation is allowed under the 1–4 rule)
- **Repo size / license:** MIT; 64 tracked files; secret/PII scan 0 findings (61 files scanned)
- **Tests:** 117 pytest · ruff 0 · mypy strict 0 (24 files) · wheel build exit 0 (35 files) · Playwright E2E 9 steps, 0 console errors · demo.sh reproduces identical digests
- **Runs without keys:** yes — `bash scripts/demo.sh`, offline and deterministic

---

## Do not paste

- `docs/SUBMISSION.md` §8 **checklist boxes** (internal status tracking only). Everything the judge
  reads is in the blocks above or in the public repository.
- Do not paste the local evaluation environment path or any account identifier (none is in the
  repository; the scan in "Pre-publication gate" confirms it).

---

## Pre-publication gate — verified 2026-12-25 00:20–00:35 KST

| Gate | Result |
| --- | --- |
| `python3 -m pytest -q` | 117 passed (exit 0) |
| `python3 -m ruff check src tests scripts` | All checks passed |
| `MYPYPATH=src python3 -m mypy src/evalgate` | Success: no issues found in 24 source files |
| `bash scripts/build.sh` | BUILD OK — `dist/evalgate-0.1.0-py3-none-any.whl`, asset manifest |
| `bash scripts/demo.sh` | identical numbers: baseline 60/60 vs regressed 29/60, gate exit 1, replay 31 blocked, benchmark P/R/F1 1.000, dataset digest `d9e0e167e828ed3d` |
| `python3 scripts/e2e.py` | PASS — 9 steps, 8 screenshots, console errors 0 (5.94 s) |
| `python3 scripts/scan_secrets.py` | scanned 61 files — secret findings 0, pii findings 0 |
| Git history PII/secret scan (all commits) | 0 findings |
| Demo screenshots | 8 present in `docs/screenshots/` (01-overview, 02-traces, 03-trace-detail, 04-replay-queue, 05-guardrails-blocked, 06-guardrails-allowed, 07-regression-gate, 08-dataset-benchmark) |

---

## After the owner's approval — the only remaining step

1. Create a public GitHub repository and push `work/future-agi-evals/` (branch `master`).
2. Capture the **free hosted Future AGI trace + dashboard** (1 trace screenshot + 1 dashboard screenshot; see `Bonus (+10)` above).
3. Open the Spaces dashboard → submit: paste Fields 1–3, the GitHub URL, the optional video URL, and attach the bonus screenshots (including the hosted trace/dashboard capture).
4. Keep the confirmation screenshot.
