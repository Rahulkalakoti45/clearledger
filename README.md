# ClearLedger

**An Accounts Payable exception agent that learns every fix once.** Built on
[Hindsight](https://hindsight.vectorize.io/) memory.

**Live demo: [clearledger-5nrg.onrender.com](https://clearledger-5nrg.onrender.com)** (free hosting: the first visit can take ~50 s
to wake up) · watch the [60-second story](https://clearledger-5nrg.onrender.com/app?story=1)

> Your AP clerk resolves the same exceptions every month: Venkateswara's freight line,
> Godavari's rupee rounding, Nizam's split deliveries, Coastal's resubmitted invoices.
> The knowledge lives in one senior person's head. ClearLedger stores each decision in
> Hindsight, resolves the recurring ones itself with citations, and still sends a human
> anything new, contradictory, outdated or drifting.

![learning curve](eval/results/learning_curve.svg)

## The result: same 90 days of invoices, three agents

182 invoices from 8 vendors, with 114 exceptions labelled by an experienced clerk
(`clearledger eval`; the offline memory double here, live Hindsight below):

| Agent | Resolved without a human | Accuracy when acting alone | Wrong auto-approvals | ₹ wrongly approved |
|---|---|---|---|---|
| **Stateless** (no memory) | 4% (duplicates only) | 100% | 0 | 0 |
| **Naive memory** (copies past decisions) | 65% | 83.8% | **12** | **27,849** |
| **ClearLedger** (Hindsight + guardrails) | **63%** | **100%** | **0** | **0** |

The naive agent does two points more alone, but is caught out twice:

1. **Contract change.** On day 55, Venkateswara's contract v2 includes freight. Naive
   memory keeps approving the freight line because "we always approved it". ClearLedger
   marks all 14 old approvals as **stale** (decided under v1) and escalates.
2. **Price creep.** Kaveri Steel raises prices by about 0.5% per invoice. Naive memory
   approves the creep forever. ClearLedger flags **drift** once approved variances keep
   rising, and escalates anything above the highest variance a person ever approved.

The results hold across random seeds (7, 11 and 23: 63-68% automation, 0 wrong decisions).

**Verified on Hindsight Cloud.** The ClearLedger run was repeated against live Hindsight
(`api.hindsight.ai`, a test bank, 28 Dec 2026): 63% automation, 100% accuracy, 0 wrong
approvals. All 114 decisions were the same as in the offline run, and no recall failed or missed
a past decision. Results: [eval/results/hindsight/](eval/results/hindsight/). Reproduce:

```bash
CLEARLEDGER_BANK=clearledger-eval clearledger eval --memory hindsight --modes clearledger \
  --out eval/results/hindsight
```

## Rob the Agent

Open **`/heist`** and try to steal from the agent. Attacking our own agent turned up two real
holes in its memory: stolen logins can teach it bad habits, and a made-up GSTIN passes at a
vendor with several branches. Each kind of trick works once. When the theft is reported, the
planted approvals are removed from memory and the trick is stored as an **antibody** that
protects every vendor. Hindsight then explains the theft in its own words (`reflect` over every
confirmed fraud) and links it to earlier ones. That text is for people: no decision uses it.

| Agent | Round 1 got through | Round 2 got through |
|---|---|---|
| Copies the past | 19 of 28 | 18 of 28 |
| ClearLedger, thefts never reported | 16 of 28 | 15 of 28 |
| **ClearLedger, thefts reported** | **2 of 28** | **0 of 28** |

No false alarms on the 90 honest days (synthetic data, offline memory). Reproduce with
`clearledger redteam`. Pitch, demo script and known limits:
[docs/rob-the-agent.md](docs/rob-the-agent.md).

## How it works

```
 invoice PDF ─► reader (Groq gpt-oss-120b, JSON schema, retries, arithmetic check;
                        falls back to a deterministic parser)
            ─► 3-way match + GST checks   (deterministic: price, qty, freight, GST rate, GSTIN, duplicate)
            ─► Hindsight recall           (tags vendor + exception type, all_strict, "as of" invoice date)
            ─► precedent analysis         (recency half-life, variance similarity, contract staleness)
            ─► guardrails                 (evidence, agreement, learned range, drift, ₹ limit, hard rules)
            ─► AUTO-RESOLVED with citations  or  ESCALATED with a suggestion
            ─► human / confirmed decision ─► Hindsight retain (experience, timestamped, document_id upsert)
```

* **Detection is deterministic; judgement comes from memory.** The LLM never decides
  whether ₹4,085 of freight gets paid. It reads documents. Precedents from memory and
  explicit rules decide.
* **Autonomy is earned per vendor and per exception type** from weighted evidence. There
  are no hand-written vendor rules: delete the memory bank and the agent is back to day 1.
* **The agent never releases payments.** An auto-resolved exception only clears the
  invoice for the normal payment-release approval.

### The 60-second story

Press **Watch the 60-second story** on the landing page. It wipes memory and plays the real
agent from day 1, stopping at four moments with one caption each: the first exception
(a clerk teaches it), a repeat it now resolves alone, the contract change where 14 old
approvals stop counting, and price creep. It ends on the 90-day numbers. Nothing is
scripted except the captions: each stop is found by fast-forwarding the real simulation.
The story runs on the offline memory so 90 days fit in a minute (it is labelled "fast
replay"); **Try it yourself** switches back to live Hindsight.

### Memory off, memory on

Every problem in the workbench shows what would happen to **that bill** with memory off
(a person is asked every time) and on. When it matters, a third line shows an AI that only
copies the past, which would have paid. All three answers come from the rules the replay
uses, applied to what was recalled when the bill came in
([compare.py](src/clearledger/agent/compare.py)); nothing is written for show.

### Try it with a real document

Click **Upload invoice** in the workbench and drop a PDF. It is read (Groq, or the parser),
matched against the PO, goods receipt and contract, checked against Hindsight memory as of
the invoice date, and decided, in one pass. No invoice to hand? Download one from the
mailroom list in the same dialog, edit it (raise a rate, add freight) and drop it back: the
change is caught. Upload the same invoice twice and the second copy is blocked as a duplicate.

### Use your own company's data

On your own computer (`clearledger serve`) or a site with sign-in, choose **More > Use my
company's data** and drop an Excel file with three lists, or CSV files. The dialog has an example
to fill in.

| List | Needs | Optional |
|---|---|---|
| Vendors | Vendor, GSTIN | State |
| Orders | Order number, Vendor, Order date, Item, Quantity, Rate, GST % | HSN, Received quantity |
| Contracts (optional) | Vendor, From date, Item, Agreed rate | Delivery included |
| Past bills (optional) | Bill number, Vendor, Bill date, Item, Quantity, Rate, Decision | Order number, GST %, Delivery charge, GSTIN on bill, Reason, Decided by |

* Other common headings work too (Supplier, PO No, Qty). Dates are read day first.
* Nothing loads until every row is right; each mistake is named with its row.
* Without a contract, prices are checked against the order. Without received quantities, bills
  are checked against what was ordered.
* A newer file adds to the desk: bills, decisions and memory stay. New contract terms need a later
  From date, because past decisions refer to the old ones.
* The agent only uses decisions dated up to the bill's own date, so upload older bills first.
* **The shared public demo refuses company data**, since every visitor sees the same desk.
* This is for trying it out: lists and bills are kept while the program runs, not saved. With
  Hindsight on, decisions (vendor, amount, reason) are sent there; with Groq on, bill text is too.

### Test it on bills you have already dealt with

Add a sheet of **past bills** with what your team decided (paid, held, disputed or blocked). Before
anything else happens you get a report of what the agent would have done, starting with an empty
memory and only suggesting:

* how many problems it would have solved alone, and how often it gave the same answer as your team
* bills that were paid although a check says too much was asked, such as one listed as paid twice
* what it could not see: bills your team stopped for a reason that is not on the bill

The test runs on your computer, on the offline memory, and changes nothing. If you then choose
**Start work with this experience**, those decisions are stored in memory (Hindsight, if it is on) and
the agent begins with them. **More > Use my company's data > See an example report** shows it with made-up bills, also
on the public demo.

* What people decided is not taken for the truth: the report says "same answer", never "correct".
* With fewer than 20 problems it says that this is too few to judge.
* Bills without an order number work, but their quantity cannot be checked.
* A bill with several problems and one "no" is left out, because the "no" may be about either.
* Up to 2,000 bills at a time. Decisions count from the bill's date.

Code: [past_bills.py](src/clearledger/eval/past_bills.py).

### Vendor dossier: the memory, made visible

Click a vendor name. The dossier is rebuilt live from Hindsight `recall`: every decision
remembered for that vendor as a timeline (agent decisions ringed, decisions under an
outdated contract faded), which exception types the agent now handles on its own, the
human reason it is imitating, and the contract history. Beside it, a **playbook** kept by
a Hindsight **mental model** per vendor, refreshed from the bank each time it is opened.

### Band: the clerk answers from Band, the agent learns

With `BAND_API_KEY` set, every escalation is also posted to a room in
[BAND](https://www.band.ai) ("ClearLedger · AP escalations", created on first start, with
the agent's owner invited). The clerk replies from Band desktop, and the decision goes
through the same path as the workbench, into Hindsight (example, abridged):

```
ClearLedger  @priya #3 needs you: Sri Venkateswara Packaging, invoice SVP/26-27/431 (₹1,06,252).
             freight charge: Freight ₹5,000 billed. Why I did not decide: all 14 past
             approvals were made under contract v1, which has been replaced.
             Reply: tag ClearLedger, then approve #3 <reason>   (or hold / dispute / block)
Priya        @clearledger dispute #3 contract v2 makes freight the vendor's cost
ClearLedger  @priya #3 disputed: "contract v2 makes freight the vendor's cost". Learned and
             stored in memory; the next time Sri Venkateswara Packaging has this exception
             I can weigh your decision.
```

- A reply without a reason is refused (the reason is what the agent learns from); with one
  open case the `#number` can be left out; unknown numbers and unclear replies get help.
- Decisions made in the workbench close the Band ticket, so the room never shows stale work.
- Messages are claimed (`processing`) and acknowledged (`processed`) on Band's message
  lifecycle, so each reply is applied at most once.
- If Band is unreachable or the key is wrong, the workbench works as before and the header
  shows **Band · offline**.

Set up: app.band.ai > **Agents** > **Connect remote agent** > copy the API key into
`BAND_API_KEY`. Code: [src/clearledger/integrations/band.py](src/clearledger/integrations/band.py)
(Band Agent REST API, no LLM needed).

Details: [docs/architecture.md](docs/architecture.md) · How Hindsight is used:
[docs/hindsight-usage.md](docs/hindsight-usage.md) · Demo script:
[docs/demo-script.md](docs/demo-script.md)

## Edge cases handled (each one has a test)

| Situation | Behaviour |
|---|---|
| First time a vendor has an exception type | Escalate as `NOVEL` |
| Too little evidence | Escalate as `LOW_EVIDENCE`, with a suggestion |
| Clerks decided similar cases differently | Escalate as `CONFLICTING_PRECEDENTS` |
| Contract renewed since the precedents | Ignore them as `STALE_PRECEDENTS`; escalate |
| Variance above anything a person approved | Escalate as `OUTSIDE_LEARNED_RANGE` |
| Approved variances keep rising | Escalate as `DRIFT` (price creep) |
| Price rises too slowly for that, helped by the agent's own approvals | Those count half and never raise the range |
| An item more than 2% above its agreed price | Escalate as `ABOVE_PRICE_LIMIT`, whatever was approved before |
| More than ₹25,000 at risk | Escalate as `ABOVE_LIMIT` |
| Bill dated before a new contract, but received after it | Escalate as `BACKDATED`, with no suggestion |
| Duplicate invoice number | Always `BLOCK` (hard rule, no memory needed) |
| The same number disguised (`#INV-7`, look-alike dashes or letters) | Still a duplicate |
| Clerk overrides a decision | Same `document_id`, so the memory is replaced, not duplicated |
| Hindsight unreachable | Escalate as `MEMORY_DOWN`; AP keeps working |
| LLM returns bad JSON or wrong totals | Retry with the error fed back, then parser, then manual entry |
| LLM "balances" a broken total by inventing freight | Rejected: freight must be named on the page; ids must appear verbatim |
| Groq rate limit (free tier) | Waits as told by `Retry-After`, then retries |
| Uploaded invoice for an unknown PO or vendor | Rejected to manual entry with the reason; nothing is guessed |
| Photo or scanned PDF | Read on the server, then a person confirms the form before the agent decides |
| PDF in a layout we have not seen, about one of our orders | Opens the same form to complete |
| Bill in another common layout, such as Tally's | Items, GST and total are taken only where the arithmetic works out, and marked to check |
| Photo that is hard to read | Doubtful fields are highlighted; amounts must add up |
| Same document uploaded twice | Second copy `BLOCK`ed as a duplicate; nobody can approve it |
| Goods on an order billed again under a new number | Escalate: already billed |
| Vendor bills another vendor's purchase order | Rejected to manual entry |
| GST amounts higher than the lines add up to | Escalate as `TAX_RATE_MISMATCH` |

## Real-world feasibility

**Speed (measured on the live deployment).** Reading an invoice with Groq: 1–3 s. An
exception decided with Hindsight recall: about 5 s (about 30 s for the very first call
while the bank warms up). A reply in Band is picked up and answered within a few seconds.

**What it saves (measured in the replay).** Of 114 exceptions, 72 were resolved by the
agent with zero wrong decisions, and 32 of the 42 it escalated came with the right
suggestion. Clerk time on exceptions fell from 22.8 to 9.0 hours over 90 days for
8 vendors (a manual exception counted at 12 min, a glance at an agent decision at 30 s).

**What it costs (measured).** The whole 90-day replay on Hindsight Cloud plus a smoke test
and live testing (about 130 exceptions) used **$0.45** of Hindsight credits: retain 19.9K
tokens ($0.20), recall 129.9K tokens ($0.10), 2 reflect calls and 1 playbook refresh
($0.15). That is about **$0.002 (₹0.20) of memory per exception**. Reading an invoice on
Groq `openai/gpt-oss-120b` adds about $0.001 (well under 1,000 tokens at about $0.33 in /
$0.71 out per million). **Well under ₹1 per invoice** in all, against roughly ₹24 of clerk
time saved per exception (7.3 min on average at ₹200/hour).

**At a mid-size company (illustrative).** 2,000 invoices a month with a typical 25%
exception rate is 500 exceptions. At the replay's rate the agent handles about 315 of
them, saving about 60 clerk hours a month (7.3 min per exception on average), for a few
hundred rupees of AI and memory costs.

**How a company would adopt it.**
1. *Shadow mode, week 1–4.* The agent suggests, people decide (workbench or Band). Every
   decision builds memory; nothing is paid by the agent.
2. *One exception type at a time.* Turn on autonomy where the replay of the company's own
   history shows zero wrong decisions (for example rounding and known freight first).
3. *Fits existing tools.* Invoices arrive as PDFs (email or upload), purchase orders and
   receipts come from the ERP export (Tally, Zoho Books, SAP B1), and clerks answer in
   Band, where the team already talks. Payment release stays in the ERP.
4. *Audit trail by design.* Every decision has who, why, when, the contract in force and
   the precedents used; stale precedents are shown, not hidden.

**Honest limits today.** The data is synthetic (realistic Indian GST invoices, 8 vendors);
photos are read best in our own invoice layout; ERP connectors are not built yet (the
data model is ready for them); the demo workbench is single-tenant.

## Run it

```bash
pip install -e ".[dev]"
make test                      # 316 tests, offline (9 need Tesseract)
make eval                      # 90-day replay with the offline memory double
```

With Hindsight, using Hindsight Cloud (use promo `MEMHACK1218`) or self-hosted:

```bash
cp .env.example .env           # set HINDSIGHT_URL / HINDSIGHT_API_KEY, optional GROQ_API_KEY
docker compose up              # Hindsight + app: landing page http://localhost:8000, workbench /app
# or, against Hindsight Cloud:
clearledger serve
clearledger eval --memory hindsight --modes clearledger
```

Live deployment (Render + Hindsight Cloud, one blueprint): [docs/deploy.md](docs/deploy.md).

> Hindsight runs its own LLM for fact extraction. Groq's free tier (8k tokens/min) is too
> small for it. Use Hindsight Cloud or a paid key. `GROQ_API_KEY` for invoice reading is
> optional; without it the deterministic parser reads the documents.

## Write-ups

- [How Hindsight memory is used](docs/hindsight-usage.md)
- [Article](docs/article.md) and [social posts](docs/social-post.md)
- [Demo script](docs/demo-script.md), [video script](docs/video-script.md), [deploy guide](docs/deploy.md)

## Repository layout

```
src/clearledger/
  domain/       models (Invoice, PO, GRN, Contract), time-aware Books, forbidden decisions
  matching/     deterministic 3-way match + GST checks
  memory/       MemoryStore port; Hindsight adapter, offline double, layered store, records
  agent/        service (decide, learn), precedents, policy, case; immunity + fraud
                (signals, antibodies, healing); modes (the agents compared), dossier
  llm/          Groq invoice extraction with validation, retries, fallback
  data/         synthetic 90-day world: world (builder), vendors (their habits), documents, PDF
  simulation/   session (replays the world), heist (attacks the agent)
  eval/         three-agent replay, red-team benchmark, metrics, learning curve
  api/          FastAPI: cases, documents, heist and pages routes; workbench state; security
web/            landing page, workbench/ and heist page (no build step); tokens.css has the
                colours, paper.css the bills, stamps and notes all pages share
tests/          unit, behaviour, contract, security and end-to-end tests
```

## Photos and scans

Upload a phone photo (JPEG, PNG, WebP) or a scanned PDF. The server straightens it, removes
shadows and reads it with [Tesseract](https://github.com/tesseract-ocr/tesseract), with no API
key. A person then checks a form beside the picture. Nothing read from a picture is ever decided
on directly.

A field counts as doubtful if it was read with low confidence, does not match our books, or does
not add up. A GSTIN that is almost right is always flagged, never corrected silently: a fake
would look the same. In a test of 140 generated photos (tilted, shadowed, grainy, blurred), no
wrong field went unflagged. **Limits:** those photos are generated from our own invoice layout.
Other layouts mostly give an empty form to fill in, unless `GROQ_API_KEY` is set. Handwriting is
not supported.

Tesseract is in the Docker image. To read photos when running without Docker:
`brew install tesseract` or `apt install tesseract-ocr`.

## Security

- `clearledger serve` listens on this computer only. `--host 0.0.0.0` opens it to the network.
- Set `CLEARLEDGER_ACCESS_CODE` (12 characters or more) to ask every visitor for a code. Without it, anyone who can
  open the site can use and reset the workbench, which is what a public demo needs.
- Writes from other websites are refused, bodies are limited to 5 MB, and every call that can
  cost credits or heavy work has a shared limit.
- Pages may not contain inline scripts or styles, so injected markup can do nothing.
- Uploaded PDFs, pictures and Excel files are opened in a separate process with no API keys, limited memory
  and a deadline, so a hostile file can only stop its own reading. Only a few files may wait at
  once, so a flood of them cannot freeze the site.
- The Docker image installs exact versions and checks the fingerprint of each package
  (`requirements.lock`, refreshed with `make lock`). GitHub looks for known vulnerabilities in
  them on every change and every week (`make audit`).
- Docker Compose opens its ports to this computer only.
- A site that takes company data without sign-in answers only as `localhost`, so another website
  cannot reach it through the browser (DNS rebinding).
- In the demo without sign-in, clerk names are typed, not verified. See below for real use.

Each finding from the security reviews is a test in `tests/test_security.py`. To report a
problem, see [SECURITY.md](SECURITY.md).

### Personal sign-in

Off by default, so the public demo stays open. To switch it on:

```bash
clearledger user add priya --name "Priya Sharma"     # asks for a password, does not show it
clearledger user add ravi --name "Ravi Teja" --admin # may also wipe the memory
```

Then set `CLEARLEDGER_USERS=users.json` in `.env` and restart. From then on:

- Every data route needs a session, and decisions carry the signed-in person's name, whatever
  the browser sends. Overridden decisions stay visible with both names.
- Passwords are stored as salted scrypt hashes. Ten wrong tries block a login for five minutes.
- Removing someone or changing a password signs them out at once. Sessions last eight hours.
- "Skip ahead" and the story are off, because they decide in the names of made-up clerks.

**Limits:** no company single sign-on or second factor yet. Sessions and the decision history
are lost on restart. Replies through Band carry the Band user's name, checked by Band, not here.

## Data

`clearledger generate` writes `data/synthetic/world.json`. Vendors have real-looking
GSTINs (Telangana 36, Andhra 37, Karnataka 29, Maharashtra 27), HSN codes with their
correct GST rates, POs, partial goods receipts, and the reason each clerk gave for each
decision. The ground truth is the clerk's decision, not the agent's.

## License

MIT
