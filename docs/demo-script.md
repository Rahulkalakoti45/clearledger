# Demo script (about 3½ minutes)

> Short on time? Press **Watch the 60-second story** on the landing page: it plays the four
> key moments below on the real agent, with captions. Record it for the submission video.

**Set-up:** `docker compose up` (or `clearledger serve` against Hindsight Cloud). Reset with
memory set to "Hindsight". Have the README results table open in a second tab.

## 0:00 The problem (20 s), on the landing page `/`
Open on the hero. Scroll to "Same invoice, three agents" and click No memory, then Naive
memory, then ClearLedger. That sets up the whole story before the live demo.

"Indian mid-size companies process thousands of invoices a month. A third have an
exception: freight not on the PO, rupee rounding, partial delivery, a branch GSTIN. A
senior clerk knows how each vendor's quirks are handled. When she is on leave, AP stops."

## 0:20 Day 1: the agent knows nothing (40 s), in the workbench `/app`
Press **Next invoice** a few times. Show a Deccan Cold Chain GSTIN mismatch:
"Memory off" and "Memory on" both ask a person, because memory is empty. Approve it and type the reason: "Mumbai
branch GSTIN, IGST is correct". "That reason just went into Hindsight as an experience,
stamped with today's date."

## 1:00 Three weeks later (40 s)
**Fast-forward** twice. KPI "resolved by agent (last 40)" climbs from 0% to 60-70%. Open a
Godavari invoice: "Resolved by the agent: APPROVE", with six precedents, who decided each
one and their weights. "It cites its evidence. It does not guess."
Point at the two lines under the question: **memory off** asks a person every time, **memory
on** handles it alone. "Same bill, same rules. The only difference is Hindsight."
Point at the consolidated observations, then ask the memory: "What should a new clerk
know about this vendor?"

## 1:40 The moment that matters: a contract change (40 s)
Fast-forward to early November. Open the Venkateswara freight exception. Fourteen past
approvals are struck through: "decided under contract v1; v2 is now in force". The agent
escalates. The red line shows it on the same bill: "Copies the past: pays the ₹4,085 without
asking." "A plain memory would have paid ₹4,085 of freight we no longer owe. That is
the difference between remembering and learning."
Click the vendor name to open its **dossier**: fourteen faded green squares (approvals
under v1), then red ones (disputes under v2). "This page is built live from Hindsight. The
playbook on the right is a Hindsight mental model that rewrites itself as AP decides."

## 2:20 A real document, live (30 s)
Click **Upload invoice**. Download the **+3% copy** of a Godavari sample from the mailroom list
(every rate raised 3%, GST and totals recomputed, as a vendor would), open it to show it is a
plain PDF, and drop it in. Watch Read → Match → Recall → Decide. The agent
escalates as `OUTSIDE_LEARNED_RANGE`: "it approves rounding, not a 3% overcharge." Drop the
same file again: blocked as a duplicate.

## 2:50 Proof (30 s)
Show the replay panel or README table: 90 days, 114 exceptions. Stateless 4%. Naive
memory 65% with ₹27,849 wrongly approved. ClearLedger 65% with zero errors and 14 clerk
hours saved per 90 days for 8 vendors.

## 3:10 Why it is feasible (15 s)
"About five seconds per exception, well under one rupee per invoice in AI and memory costs, measured on Hindsight Cloud,,
against about twenty-five rupees of clerk time saved. It starts in shadow mode: the agent
suggests, people decide, in the workbench or in Band, and autonomy is switched on one
exception type at a time."

## 3:25 Close (10 s)
"Every fix is learned once. Nothing is paid without a human. Next: Tally and Zoho
connectors and GSTR-2B reconciliation."
