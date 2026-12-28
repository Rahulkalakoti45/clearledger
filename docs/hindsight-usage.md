# How ClearLedger uses Hindsight

Memory is the product. Without it, the same agent resolves 4% of exceptions (duplicates,
by hard rule). With Hindsight it resolves 63% with zero wrong decisions. All of that
learning lives in one Hindsight bank: there are no vendor-specific rules in the code.

## The bank

`HindsightMemory.ensure_bank()` (in `src/clearledger/memory/hindsight_store.py`):

| Setting | Value | Why |
|---|---|---|
| `mission` | "institutional memory of an AP team at an Indian food manufacturer…" | Frames extraction and reflection |
| `retain_mission` | keep vendor, exception type, resolution, variance, contract version, reason; GSTINs exact | Extracted facts keep the numbers an auditor needs |
| `observations_mission` | form beliefs about each vendor's billing habits | Drives consolidated per-vendor observations |
| disposition | skepticism 4, literalism 4, empathy 2 | A cautious AP analyst, not a people-pleaser |
| directives | never recommend paying a duplicate; newer contracts override old precedents; always cite decisions with dates | Hard rules applied to every `reflect` |

## retain: every decision becomes an experience

When a clerk resolves an exception, or the agent resolves one at payment release,
`ApAgent.resolve` retains:

```python
client.retain(
    bank_id,
    "On 2026-10-06, Priya Sharma approved a FREIGHT_CHARGE exception on invoice "
    "SVP/26-27/417 from vendor Sri Venkateswara Packaging (V01). Issue: Freight of Rs 2,214 "
    "(1.49%) billed (not on the PO). ... under contract version 1. Reason given: Freight "
    "billed separately is the standing arrangement with Venkateswara, agreed with procurement.",
    timestamp=datetime(2026, 10, 6, 23, 59),        # anchored to the day of the decision
    document_id="resolution:<invoice>:FREIGHT_CHARGE",  # override => upsert, not duplicate
    tags=["vendor:V01", "exception:FREIGHT_CHARGE"],
    metadata={... exact numbers: resolution, variance_pct, contract_version, decided_on ...},
    observation_scopes=[["vendor:V01"]],           # consolidate beliefs per vendor
)
```

Contracts are retained too, as world facts (`contract:V01:v2`), on the day they take effect.

## recall: precedents, as of the invoice date

```python
client.recall(
    bank_id,
    "How were FREIGHT_CHARGE exceptions on invoices from Sri Venkateswara Packaging resolved, and why?",
    tags=["vendor:V01", "exception:FREIGHT_CHARGE"],
    tags_match="all_strict",
    query_timestamp="2026-11-08T23:59:00",
    types=["world", "experience"],
    budget="mid",
)
```

* `all_strict` tag matching: one bank serves every vendor with no cross-talk.
* `query_timestamp`: the 90-day replay asks "as of day N", so nothing leaks from the future.
* Hindsight's hybrid retrieval (semantic, BM25, graph, temporal) finds the facts. The
  metadata carries the exact numbers, so the agent reasons over figures, not paraphrases.
  Several facts extracted from one decision are deduplicated by `document_id`.

## Observations: what the agent has learned

For the workbench, the agent also recalls `types=["observation"]` scoped to the vendor.
These are Hindsight's consolidated beliefs, for example "Godavari rounds per-litre prices
up to the next rupee and AP accepts it". They are shown next to each case, so a judge can
watch the agent's picture of a vendor form over time.

## Mental models: a living playbook per vendor

Opening a vendor dossier calls `refresh_mental_model` on `playbook-<vendor>`, creating it
with `create_mental_model` on first use: a source query ("write the AP playbook for this
vendor: how each exception type is resolved, why, under which contract, what changed")
scoped by `tags=["vendor:<id>"]`. Hindsight keeps the model's content current as new
decisions are retained, so the playbook is never written by hand and never goes stale. If
the model is not ready, the adapter falls back to `reflect` with the same question.

The dossier beside it is built from a single `recall` with the vendor tag and
`query_timestamp` set to the current day. Wipe the bank and both are empty again.

## reflect: ask the memory

The "Ask the memory" panel calls `reflect` with the vendor tag. Mission, disposition and
directives shape the answer, and `include_facts=True` returns the memories it relied on.
Typical questions: "What should a new clerk know about Kaveri Steel?", "Why do we hold
Nizam invoices?"

## Learning versus remembering

Plain retrieval would copy the past. ClearLedger's precedent analysis (in
`src/clearledger/agent/precedents.py`) turns recalled memories into judgement:

* **Recency.** A precedent's weight halves every 45 days.
* **Similarity.** A 0.5% rounding approval says little about a 4% overcharge.
* **Dominance.** A larger overcharge than one already disputed is at least as disputable.
* **Staleness.** Precedents decided under an older contract version carry no weight.
* **Who decided.** The agent's own decisions count half, and only a person's approval widens the
  range it may approve in. Otherwise it could convince itself, one small step at a time.
* **Drift.** Approved variances that keep rising are escalated, not trusted.

The eval's "naive memory" agent turns these off. It does two points more alone and
makes 12 wrong approvals. That gap is the value of learning over plain recall.

The workbench shows the same gap on every single problem: memory off, memory on, and, when it
differs, an agent that copies the past (`src/clearledger/agent/compare.py`).
