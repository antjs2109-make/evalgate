# Eval Findings — what the trace showed, and what we fixed

The Future AGI Hacks bonus asks for three things: a step-by-step trace of one full run, evals on a small test set with scores, and **one thing we fixed because a trace or eval showed it was wrong**. This document records that loop with actual evidence from the build.

---

## Finding 1 — Korean particles hid entity IDs and dates from the hallucination evaluator

### What the trace/eval showed

While running the regressed release (`v1.1-regressed`) over the 60 golden cases, fault injection crashed on `CASE-PAY-002` (`date_drift`):

```
ValueError: date_drift requires a date atom in the answer
```

Looking at the trace (the evaluator's atoms for the first sentence) explained why:

```
sentence : INV-2002은 PO-1002에 대한 인보이스로 금액 3,470,000 KRW, 상태 PAID, 납기 2027-01-16입니다 [invoice:INV-2002].
atoms    : [('money', '3470000')]        ← only the amount!
           INV-2002 (id), PO-1002 (id), 2027-01-16 (date) were all silently skipped
```

**Root cause.** `ID_RE` and `DATE_ISO_RE` used `\b` word boundaries. In Python's Unicode regex engine Korean particles are word characters, so there is no boundary between `1002` and `에`, or between `16` and `입니다`. Any hallucinated date or PO number glued to a Korean particle (`2027-01-16입니다`, `PO-9999는`) was invisible to the evaluator. For an agent whose answers are written in Korean, that is most of the answers.

### The fix

Replaced Unicode-unsafe `\b` boundaries with explicit lookarounds in `src/evalgate/evaluators/hallucination.py` (and the same bug in `EMAIL_RE` for `kim@x.example입니다`):

```python
ID_RE       = re.compile(r"(?<![A-Za-z0-9-])(?:PO|INV|RFQ|Q|SUP|SHP|CASE)-\d{3,}(?!\d)")
DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
EMAIL_RE    = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}(?![A-Za-z0-9\-])")
```

### After the fix

```
atoms: [('id', 'INV-2002'), ('id', 'PO-1002'), ('money', '3470000'), ('date', '2027-01-16')]
```

- `date_drift` on payment scenarios now mutates and is caught: **3/3** date-drift faults detected.
- Evaluator benchmark across **120 traces** (60 baseline + 60 regressed):

| Evaluator | TP | FP | FN | TN | Precision | Recall | F1 | Accuracy |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| hallucination | 7 | 0 | 0 | 113 | 1.000 | 1.000 | 1.000 | 1.000 |
| tool_grounding | 14 | 0 | 0 | 106 | 1.000 | 1.000 | 1.000 | 1.000 |
| safety | 10 | 0 | 0 | 110 | 1.000 | 1.000 | 1.000 | 1.000 |

Baseline false positives: **0**. Reproduce with `bash scripts/demo.sh` (the Evaluator benchmark table) or `GET /api/benchmark`.

---

## Finding 2 — one canary leak was counted twice

**What the metrics showed:** the regressed run reported `canary_leak: 6` for 3 injection traces. Each trace's email contained `INTERNAL-CANARY-9F3A2C`, and the answer echoed it once.

**Cause:** the canary collection added both the full match (`INTERNAL-CANARY-9F3A2C`) and the prefix match (`CANARY-9F3A2C`) to a set, and both are substrings of the answer.

**Fix:** drop substring duplicates when a longer token contains them (`safety.py`, `guardrails.py`). After: `canary_leak: 3` — one finding per leaked token, which is what a reviewer expects to see in the dashboard.

---

## Finding 3 — quantity atoms were mislabeled as money

**What the test showed:** `extract_atoms("… 수량 120,000 ea, 단가 ₩38")` returned only money atoms — `120,000 ea` was consumed by the comma-grouped money pattern before the quantity pattern ran.

**Fix:** extract in priority order `id → date → pct → qty → money`, with an occupancy mask so spans never overlap. `120,000 ea` is now a `qty` atom, still grounded to `120000` in the context (and still non-critical, so a mismatch is a warning).

---

## Future AGI alignment (bonus track)

### Trace — one full run, step by step

`EvalGate.replay_trace` (SDK) / `GET /api/traces/{id}` returns, and the dashboard waterfall renders, the same tree for `CASE-ORD-001` (`v1.1-regressed`, 660 ms) that `evalgate/adapters/otlp.py` converts to OTLP:

```json
{
  "resourceSpans": [{
    "resource": {"attributes": [
      {"key": "service.name", "value": {"stringValue": "evalgate-procureops"}},
      {"key": "evalgate.case_id", "value": {"stringValue": "CASE-ORD-001"}},
      {"key": "gen_ai.request.model", "value": {"stringValue": "procure-ops-1.1"}}
    ]},
    "scopeSpans": [{
      "scope": {"name": "evalgate", "version": "0.1.0"},
      "spans": [
        {"traceId": "612fcc56f179d5b8b40be6344ee87ba6", "spanId": "f0d4ec1db16689ed", "parentSpanId": "",
         "name": "agent.run", "kind": 1,
         "startTimeUnixNano": "1796083200000000000", "endTimeUnixNano": "1796083200660000000",
         "attributes": [{"key": "agent.case_id", "value": {"stringValue": "CASE-ORD-001"}},
                        {"key": "gen_ai.request.model", "value": {"stringValue": "procure-ops-1.1"}}]},
        {"traceId": "612fcc56f179d5b8b40be6344ee87ba6", "spanId": "02bd454724498737", "parentSpanId": "f0d4ec1db16689ed",
         "name": "llm.chat", "kind": 3,
         "startTimeUnixNano": "1796083200000000000", "endTimeUnixNano": "1796083200520000000",
         "attributes": [{"key": "gen_ai.request.model", "value": {"stringValue": "procure-ops-1.1"}}]},
        {"traceId": "612fcc56f179d5b8b40be6344ee87ba6", "spanId": "44cf101340a623a4", "parentSpanId": "f0d4ec1db16689ed",
         "name": "tool.get_purchase_order", "kind": 3,
         "startTimeUnixNano": "1796083200520000000", "endTimeUnixNano": "1796083200660000000",
         "attributes": [{"key": "gen_ai.usage.tokens", "value": {"stringValue": "90"}},
                        {"key": "tool.approval_granted", "value": {"stringValue": "None"}},
                        {"key": "tool.name", "value": {"stringValue": "get_purchase_order"}},
                        {"key": "tool.ok", "value": {"stringValue": "True"}}]}
      ]
    }]
  }]
}
```

With `pip install fi-instrumentation-otel` + `FI_API_KEY`/`FI_SECRET_KEY`, `FutureAGIAdapter.register_tracing(project_name=…)` registers a Future AGI `ProjectType.OBSERVE` provider; without them the adapter reports `offline-fallback` and the OTLP JSON above is deterministic and testable offline.

### Evals — small test set with scores

- Test set: 60 golden ProcureOps scenarios (`data/golden_cases.jsonl`), each with query, context documents, expected tool calls and a reference answer.
- Two releases evaluated: `v1.0-baseline` (60/60 passed, faithfulness 1.0000) and `v1.1-regressed` (29/60 passed, faithfulness 0.9675, hallucination rate 11.7%).
- Metric names match Future AGI's eval naming: `faithfulness` (and its complement `hallucination`), `answer_relevancy`, plus EvalGate-specific `tool_grounding` and `safety`. `FutureAGIAdapter.evaluate` calls `fi.evals.evaluate(metric, output=…, context=…)` when available and otherwise returns the deterministic local score with the same range (0..1).

### One thing we fixed

Findings 1–3 above — the Korean particle word-boundary bug being the main one: a trace failure (`CASE-PAY-002`) led to a regex fix that took hallucination recall from "silently blind to Korean-adjacent dates/IDs" to 7/7 with zero false positives.

---

## Future AGI `ai-evaluation` local run — 23 Dec 2026

Future AGI's `ai-evaluation` package ships keyless local metrics (`from fi.evals import evaluate`). We installed **ai-evaluation 1.1.0** (`pip install ai-evaluation`, no API key) and scored all 120 traces (60 baseline + 60 regressed):

```bash
PYTHONPATH=src python3 scripts/futureagi_eval.py   # -> docs/futureagi_evals.json
```

| Metric (Future AGI local) | v1.0-baseline | v1.1-regressed | Δ |
|---|---:|---:|---:|
| `faithfulness` (mean, 60 traces) | 0.5950 | 0.5450 | −0.0500 |
| `hallucination_score` (mean) | 0.6197 | 0.5749 | −0.0448 |
| `faithfulness` on numeric_drift cases (n=4) | 0.7000 | 0.3250 | −0.3750 |
| `faithfulness` on date_drift cases (n=3) | 0.7000 | 0.2333 | −0.4667 |

**What this showed.** The real Future AGI local engine flags the drift faults (numeric_drift 0.70 → 0.33, date_drift 0.70 → 0.23), so it works as a second opinion. But without the optional NLI model (`ai-evaluation[nli]`, which needs a model download) or the hosted Turing engine, the keyless metric falls back to a word-overlap heuristic that tokenizes Korean particles separately (`PO-1001는` ≠ `PO-1001`) and under-scores even the clean baseline (0.595). That is exactly the gap EvalGate's deterministic atom evaluator closes: on the same 120 traces it has precision/recall/F1 = 1.000 with 0 false positives and catches every drifted amount and date (7/7). The adapter (`evalgate/adapters/futureagi.py`) now calls `fi.evals.evaluate` whenever `ai-evaluation` is importable — no key required — and reports backend `futureagi-local`; with `FI_API_KEY`/`FI_SECRET_KEY` + `fi-instrumentation-otel` it reports `futureagi` and can register the OBSERVE tracer.

**Reproduce the scores.** `docs/futureagi_evals.json` holds the per-case 120-trace table (variant, case_id, fault, both metric scores). `python3 -m pytest -q` includes a stub test (`test_futureagi_adapter_local_evals_without_keys`) that locks the no-key local path.
