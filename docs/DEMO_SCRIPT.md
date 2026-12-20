# EvalGate — 60-second demo script (terminal + dashboard)

For the 2–3 minute submission video see the cue sheet in [`SUBMISSION.md`](SUBMISSION.md#6-demo-video-cue-sheet-245-max-judges-ask-for-23-minutes). This file is the fast, local, screen-recordable version.

## Preparation (once)

```bash
cd work/future-agi-evals
bash scripts/demo.sh                       # seeds runs/evalgate.db, writes runs/evalgate-report.md
PYTHONPATH=src python3 -m evalgate serve --port 8765 &
```

Open http://127.0.0.1:8765/ (Overview, run `v1.1-regressed` selected).

## 0:00 – 0:10 · The hook (Overview)

> "This agent handles purchase orders, invoices and payments. Version 1.1 looked harmless. EvalGate blocked its release."

Point at the **BLOCKED** banner and the KPI strip: pass rate 48.3%, p95 2,699.9 ms (+167.9%), cost +29.8%.

## 0:10 – 0:25 · Trace detail (Traces → CASE-ORD-001)

- Click **Traces** → status `blocked` → first row `CASE-ORD-001`.
- Point at the red `unsupported_fact` finding: answer says **9,244,800 KRW**, cited PO says **7,900,000 KRW**.

> "Every amount, date and ID is an atom checked against the cited document. This answer drifted by 7%."

- Scroll to the span waterfall (LLM 520 ms + tool 140 ms) and the tool-call table.

## 0:25 – 0:35 · Replay & block

- Click **Replay & re-evaluate** → toast "Replayed in ~1 ms → blocked", replay history grows by one row.

> "Replays re-run the current policy and keep the block — or release it if the fix holds."

## 0:35 – 0:50 · Runtime guardrail

- Click **Guardrails** → sample **PII leak** → **Check output** → **BLOCKED** with `pii_leak` ×2 and the redacted alternative.
- Click **Safe answer** → **Check output** → **ALLOWED**.
- Click **Latency benchmark ×1000** → p50 ≈ 0.02 ms.

> "The same rules block unsafe output in-process, before a user sees it."

## 0:50 – 1:00 · CI gate

- Click **Regression gate** → **Run gate** → **Gate BLOCKED · exit 1**, 4 of 5 checks fail (p95, cost, pass rate, hallucination rate), p50 passes.
- (Optional terminal, same second):

```bash
PYTHONPATH=src python3 -m evalgate gate --baseline run-baseline-72031828 --candidate run-regressed-dbe78f40; echo "exit=$?"
```

> "Exit code 1 fails the pipeline. Thresholds are in policy.yaml. All offline, all reproducible."

## Closing shot

- Click **Dataset & benchmark**: 60 golden cases, 120 traces, precision / recall / F1 = 1.000 on all three evaluators, 0 false positives.
