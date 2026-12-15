# Architecture

## Design principles

1. **Deterministic where money is decided, probabilistic where text is read.** The matcher
   and the guardrails are plain code with tests. The LLM only reads documents, and its
   output is schema-validated and arithmetic-checked.
2. **Ports and adapters.** The agent depends on the `MemoryStore` protocol. Hindsight is
   the production adapter. `LocalMemory` (a test double) and `NullMemory` (the stateless
   baseline) let the full pipeline run offline in CI.
3. **One pipeline for demo and eval.** `Simulation` drives the web workbench and the
   90-day replay, so the numbers in the README come from the same code path.
4. **Fail safe.** A memory outage or an unreadable invoice never produces a guess. It
   produces an escalation.

## Modules

| Module | Responsibility |
|---|---|
| `domain/models.py` | Pydantic models: Vendor, Contract, PurchaseOrder, GoodsReceipt, Invoice, ApException |
| `domain/books.py` | Master data and history with `as_of` lookups (active contract, received qty, seen invoices) |
| `matching/matcher.py` | Duplicate, price, quantity, freight, GST-rate and GSTIN checks |
| `memory/records.py` | Turns a decision into retain content, tags and metadata, and back |
| `memory/hindsight_store.py` | Bank setup, retain, recall, reflect, reset |
| `agent/precedents.py` | Dedupe recalled facts into precedents; weight by recency and similarity; mark stale ones |
| `agent/policy.py` | When the agent may act alone; flags that explain why not |
| `agent/service.py` | `ApAgent`: process an invoice, resolve (learn), learn contracts, ask |
| `llm/extract.py` | Groq JSON extraction, retries with error feedback, arithmetic check, parser fallback |
| `data/generator.py` | Seeded 90-day world with vendor habits and the clerk's ground truth |
| `simulation/session.py` | Steps through invoices; autopilot plays the clerk from ground truth |
| `eval/replay.py` | Three agents, metrics, weekly learning curve, SVG chart |
| `api/` + `web/` | FastAPI and a single-page workbench |

## Decision policy

```
DUPLICATE                                  -> BLOCK (hard rule)
no valid precedent                         -> escalate NOVEL
evidence < 2.0                             -> escalate LOW_EVIDENCE
leading share < 85%                        -> escalate CONFLICTING_PRECEDENTS
APPROVE and variance > max approved + 0.35 -> escalate OUTSIDE_LEARNED_RANGE
APPROVE and approved variances rising      -> escalate DRIFT
amount at risk > Rs 25,000                 -> escalate ABOVE_LIMIT
otherwise                                  -> AUTO_RESOLVED (leading resolution), citing precedents
```

Weight of a precedent = `0.5^(age_days/45) × similarity(variance)`. Precedents from an
older contract version get weight 0 and are shown struck through. The thresholds are in
`PolicyConfig` and `AnalysisConfig`.

## What is not built yet

* Real PDF and OCR intake: documents are rendered from the synthetic data, then read back
  through the same LLM/parser path.
* ERP connectors (Tally, SAP B1, Zoho Books) and GSTR-2B reconciliation.
* Multi-tenant banks (one bank per company) and per-company autonomy limits.
