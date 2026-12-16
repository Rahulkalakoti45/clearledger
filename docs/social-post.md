# Social posts

Attach a 20–30 second screen clip (the story, or a Band reply being learned) for best reach.

## LinkedIn

Accounts-payable clerks resolve the same invoice exceptions again and again: the 0.4% price
difference that's always approved, the freight line the contract allows.

For the #Hindsight hackathon I built ClearLedger, an AP agent that learns each exception from
the team's own decisions (stored in Hindsight memory) and handles it alone the next time.

The surprising part was that memory can be dangerous. A "copy what we did before" agent made
12 wrong approvals (₹27,849) in a 90-day replay:
• it kept approving freight after the contract changed
• it approved a vendor's slow price creep forever

ClearLedger marks precedents from an old contract as stale, detects drift, and escalates
anything above what a human ever approved.

Result over 90 days, 114 exceptions: 65% resolved without a human, 100% accurate, 0 wrong
approvals, verified on Hindsight Cloud.

Escalations land in a BAND room; the clerk replies there and the agent learns from it.

Built with Hindsight (retain / recall / reflect / mental models), BAND, Groq gpt-oss-120b for
invoice reading, FastAPI.

Demo: https://clearledger-5nrg.onrender.com
Code: github.com/Rahulkalakoti45/clearledger

#AIagents #AgentMemory #Fintech #AccountsPayable #Hackathon @Vectorize

## X / Twitter

Built an accounts-payable agent that learns every invoice exception once, using @vectorize_io
Hindsight memory.

Naive memory: 12 wrong approvals (₹27,849) in 90 days.
ClearLedger: 65% automated, 0 wrong. It knows when a precedent went stale.

https://clearledger-5nrg.onrender.com
github.com/Rahulkalakoti45/clearledger
