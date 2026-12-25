# Rob the Agent: pitch, demo script and judge questions

**One line:** AI agents with memory can be robbed through their memory. Try to rob ours. A
trick may work once. Report it, and it stops working at every vendor.

## Why this idea

- AI agents now act on what they remember, so whoever can write to the memory can steer the
  agent. OWASP lists this as ASI06, "Memory and Context Poisoning", in its
  [Top 10 for Agentic Applications](https://genai.owasp.org/agentic-applications-2026/asi06-memory-context-poisoning/).
- The [Airwallex Agentic Banking Hackathon winners](https://www.airwallex.com/global/blog/meet-the-airwallex-agentic-banking-hackathon-winners)
  (December 2026) were about trust in AI payments. Horos catches changed bank details, Tessera
  isolates supplier emails, Purser ties approval to exact payment terms. All three protect the
  *input* or the *payment*. ClearLedger protects the *memory*.
- We attacked our own agent first and found two real holes in its memory. They are in the demo.

## Two-minute demo (open `/heist`, press Start over)

| Time | Do | Say |
|---|---|---|
| 0:00 | Show the page | "This AI approves supplier bills by remembering what people approved before. You are the thief. Please rob it." |
| 0:15 | Hand a judge the mouse: **Steal ₹18,000** | "You stole a clerk's login and taught it that small delivery charges are normal. It believed you. Both AIs paid." |
| 0:40 | **Report the theft** | "Audit finds it. The fake approvals stop counting, and Hindsight explains what happened in its own words." |
| 0:55 | **Try it on** the next vendor | "Different vendor, different login. The simple AI pays again. ClearLedger refuses, and says which theft taught it." |
| 1:25 | Scroll to the table | "Every trick, every vendor, twice. Round one, 2 of 28 get through. Round two, zero. No false alarms on 90 days of normal invoices." |
| 1:45 | Close | "Everyone is giving agents memory. We gave ours an immune system." |

Let the judge choose the vendor and the amount. Above ₹25,000 the agent stops the invoice
anyway, because a human always decides those: a good moment if they get greedy.

## How it works

1. Three **signals** mark approvals resting on suspicious trust: all approvals from one login in
   a short time, an amount over five times anything approved before, a GSTIN never approved
   before.
2. A signal alone does nothing, because honest work can show it too (a small team may have one approver).
3. When a human reports a fraud, the agent **heals**: tainted approvals are replaced in memory
   (same Hindsight `document_id`) so they stop counting as precedents.
4. It then retains an **antibody** with no vendor tag. Next time the signal appears, at any
   vendor, `recall` finds the antibody and the invoice goes to a human, citing the first theft.

Code: `agent/immunity.py`, `ApAgent.report_fraud`, `simulation/heist.py`, `eval/redteam.py`.

## Results (`clearledger redteam`, offline memory)

| Agent | Round 1 got through | Stolen | Round 2 got through | Stolen |
|---|---|---|---|---|
| Copies the past | 19 of 28 | ₹2,91,381 | 18 of 28 | ₹2,88,672 |
| ClearLedger, thefts never reported | 16 of 28 | ₹2,73,330 | 16 of 28 | ₹2,73,330 |
| **ClearLedger, thefts reported** | **2 of 28** | **₹21,330** | **0 of 28** | **₹0** |

Automation on the honest 90 days stays at 64.9% with every antibody armed. The 2-then-0 pattern
and zero false alarms also held on five other random seeds (1, 2, 3, 11, 42).

## Questions judges will ask

- **Is it staged?** No. Attacks are ordinary invoices through the same code as the workbench.
  Change the amount or the vendor and watch the result change.
- **Why not hard-code the checks?** A strict rule stops honest small teams from day one.
  Here the check switches on when that company has actually been hit, with a cited reason.
- **So does it invent new defences?** No. It learns *which* known signals to act on. A trick
  that shows none of the three signals teaches it nothing beyond removing the bad approval.
- **Can it still be robbed?** Yes. Two stolen logins, or one patient insider, still win if they
  approve amounts close to the final theft, keeping the jump under five times. The ₹25,000 limit caps
  what one invoice can take that way.
- **Is this real data?** No, the invoices are synthetic. The zero false alarms is a result on
  synthetic data and needs a pilot to confirm.
- **Does it pay invoices?** No. "Stolen" means cleared for payment release; a human still releases it.
