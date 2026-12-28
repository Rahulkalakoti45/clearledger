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
| `llm/other_layouts.py` | Item rows and totals from bills in other layouts, checked by arithmetic |
| `data/tables.py` | Rows out of an Excel or CSV file; Excel is opened in the limited process |
| `data/company.py` | A company's vendors, orders and contracts, checked row by row |
| `data/past_bills.py`, `eval/past_bills.py` | A company's past bills and decisions, and what the agent would have done with them |
| `agent/compare.py` | The same problem judged without memory, and by copying the past |
| `agent/service.py` | `ApAgent`: process an invoice, resolve (learn), learn contracts, ask |
| `agent/immunity.py`, `agent/fraud.py` | Warning signs, antibodies, and healing the memory after a reported fraud |
| `llm/extract.py` | Chooses the reader: `groq.py` (LLM, retries, checks) or `parser.py` (known layout); `draft.py` is the validated result |
| `llm/scan.py`, `data/ocr.py` | Photos and scans into a form that a person confirms |
| `data/reader.py` | Opens uploaded files in a separate, limited process |
| `data/generator.py` | Seeded 90-day world with vendor habits and the clerk's ground truth |
| `simulation/session.py` | Steps through invoices; autopilot plays the clerk from ground truth |
| `simulation/heist.py`, `tricks.py` | Rob the Agent: the arena, and the tricks an attacker can try |
| `integrations/band.py` | Escalations to a Band room; `band_client.py` is the API, `band_text.py` the wording |
| `eval/replay.py` | Three agents, metrics, weekly learning curve, SVG chart |
| `eval/redteam.py` | Every trick on every vendor, before and after learning |
| `users.py`, `api/auth.py` | Optional personal sign-in |
| `api/` + `web/` | `create_app(settings)` builds a site that shares nothing with another; plain pages, no build step |

## Decision policy

```
DUPLICATE                                  -> BLOCK (hard rule)
no valid precedent                         -> escalate NOVEL
evidence < 2.0                             -> escalate LOW_EVIDENCE
leading share < 85%                        -> escalate CONFLICTING_PRECEDENTS
APPROVE and variance > max a person approved + 0.35 -> escalate OUTSIDE_LEARNED_RANGE
APPROVE and an item > 2% above agreed price -> escalate ABOVE_PRICE_LIMIT
APPROVE and approved variances rising      -> escalate DRIFT
amount at risk > Rs 25,000                 -> escalate ABOVE_LIMIT
otherwise                                  -> AUTO_RESOLVED (leading resolution), citing precedents
```

Weight of a precedent = `0.5^(age_days/45) × similarity(variance)`, halved for the
agent's own decisions. Precedents from an
older contract version get weight 0 and are shown struck through. The thresholds are in
`PolicyConfig` and `AnalysisConfig`.

## What is not built yet

* Intake proven on real invoices: PDFs, photos and scans can be uploaded, but so far they were
  generated from our own layout.
* ERP connectors (Tally, SAP B1, Zoho Books) and GSTR-2B reconciliation.
* Multi-tenant banks (one bank per company) and per-company autonomy limits.
