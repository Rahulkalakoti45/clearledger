# An AP agent that learns every exception once, and knows when the past no longer applies

*Built for the "AI Agents That Learn Using Hindsight" hackathon. Live demo: https://clearledger-5nrg.onrender.com · Code: github.com/Rahulkalakoti45/clearledger*

## The problem nobody automates

Every company that buys things runs a three-way match: the purchase order, the goods receipt
and the vendor's invoice must agree before money leaves. Most invoices match. The ones that
don't (a price 0.4% above the PO, a freight line nobody ordered, a GSTIN typo, a duplicate)
land in an exceptions queue, and a clerk resolves them by hand.

The frustrating part: the clerk resolves *the same exceptions* over and over. Godavari Agro's
oil price is always a few paise above the PO and always approved. Venkateswara always adds
freight and the contract allows it. Rules engines can't capture this, because the knowledge
lives in people's heads ("we accept up to half a percent from them, they're on a rolling rate").

## The idea: precedent, not rules

ClearLedger is an exception agent whose knowledge is the team's own past decisions, stored in
**Hindsight**. When an exception arrives it:

1. **Recalls** similar past decisions for that vendor and exception type (`recall`, filtered by
   vendor and type tags).
2. **Weighs** them: recent, same-contract precedents count; decisions made under an older
   contract are marked **stale**; variances above anything ever approved don't count.
3. **Acts alone only when the evidence is strong**: enough live precedents, all agreeing,
   inside the learned range, no guardrail tripped. Otherwise it hands the case to a human
   with the precedents attached.
4. **Retains** the human's decision and reason (`retain`), so next time it can act.

Ask-the-memory uses `reflect`, and each vendor gets a **playbook**, a Hindsight mental model
refreshed from the latest decisions whenever it is opened.

## Why naive memory is dangerous

The interesting failures came from memory itself. I built a "naive memory" agent that simply
copies past decisions. On a 90-day replay it automates 65%, against 63% for ClearLedger, but makes
**12 wrong approvals worth ₹27,849**:

- **Contract change.** On day 55 a vendor's new contract makes freight their responsibility.
  Naive memory keeps approving freight ("we always did"). ClearLedger sees all 14 old approvals
  were made under contract v1, marks them stale, and escalates.
- **Price creep.** Another vendor raises prices ~0.5% per invoice. Each step looks like the last
  approved one. ClearLedger detects that approved variances keep rising (drift) and refuses
  anything above the highest variance a human ever signed off.

Memory that never forgets is a liability in finance. The design goal became: *remember
everything, but know when the past stops applying.*

## Results (same 90 days, 182 invoices, 114 exceptions)

| Agent | Resolved without a human | Accuracy alone | Wrong approvals |
|---|---|---|---|
| Stateless | 4% | 100% | 0 |
| Naive memory | 65% | 83.8% | 12 (₹27,849) |
| **ClearLedger** | **63%** | **100%** | **0** |

Weekly automation climbs from 0% in week 1 to 100% in the final weeks. The full replay was
re-run on **Hindsight Cloud** with identical results, and CI re-runs it on every push and fails
if a single wrong approval appears.

## Reading real invoices without trusting the LLM

Uploaded PDFs are read by `openai/gpt-oss-120b` on Groq, and the reading is checked, not trusted:
JSON must validate, line amounts and tax must add up, and identifiers must appear on the page.
In live testing the model once "balanced" a broken total by inventing a freight charge; now
freight is only accepted if the document names it. If the LLM fails, a deterministic parser
takes over, and if that fails the invoice goes to manual entry. Duplicates are blocked whatever
memory says.

## What I learned

- **Make memory visible.** The vendor dossier (every past decision, faded when stale) is what
  makes people trust the agent's choices.
- **Evaluation is the product.** A replay with a labelled ground truth turned "it seems smart"
  into numbers, and caught my own bugs.
- **Guardrails belong outside the memory.** Precedent decides the easy cases; hard limits
  (duplicates, unknown POs, amounts above anything learned) never depend on recall.

Try the 60-second story on the landing page: it replays 90 days and stops at each moment the
agent learns, refuses stale precedent, or catches drift.
