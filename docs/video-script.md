# Demo video script (about 2 min 50 s)

Two kinds of recording, done separately and combined in editing:

* **FACE** clips: you talking to the camera. Short, one per take, named `face-1.mov` … `face-4.mov`.
* **SCREEN** clips: the app, no face. Named `screen-1.mov` … `screen-4.mov`.

In the final video your face sits in a round bubble in the bottom corner while the screen plays,
and fills the frame for the opening and closing lines.

---

## FACE 1 · The hook (0:00 – 0:15)

> "Every company that buys things gets invoices that don't match the order. A price is a rupee
> off, freight shows up that nobody agreed, a GST number is from a branch office.
> A senior clerk knows how to handle each one. When she's on leave, accounts payable stops.
> We built an agent that learns what she knows."

*(Look at the camera. Small smile on the last line.)*

## FACE 2 · What it is (0:15 – 0:25)

> "This is ClearLedger. It handles invoice exceptions using Hindsight memory. It learns from
> every decision your team makes, and, the important part, it knows when the past no longer applies."

---

## SCREEN 1 · The 60-second story (0:25 – 1:35)

**Do:** Open `localhost:8000` (or the live URL). Wait 2 s on the hero. Click
**Watch the 60-second story**. Let it play. Press **Next** as soon as you finish each line.

Voice-over (record your voice while screen recording, or read it again in FACE 3 later):

1. *Day 1 caption appears*
   > "Day one, memory is empty. A GST mismatch comes in. The agent has never seen one, so it asks.
   > The clerk approves and types why. That reason goes into Hindsight."

2. *"A few weeks later"*
   > "Weeks later, the same situation. Now the agent resolves it alone, and shows exactly which past
   > decisions it relied on, and how much each one counted."

3. *"Then the contract changes"* (**the key moment, slow down**)
   > "Here is where most memory systems fail. This vendor's new contract includes freight. Memory has
   > fourteen approvals of freight. A naive agent would pay ₹4,085 again. ClearLedger sees that all
   > fourteen were made under the old contract, ignores them, and asks a human."

4. *"Price creep"*
   > "And this vendor's overcharge creeps up: half a percent, one, one point six. Each invoice looks
   > fine alone. The agent sees the trend and stops."

5. *End card*
   > "Ninety days of invoices. Sixty-five percent handled by the agent. Zero rupees wrongly approved.
   > The naive memory agent wrongly approved twenty-seven thousand."

## SCREEN 2 · A real document (1:35 – 1:55)

**Do:** Click **Try it yourself** on the end card → **Upload invoice** → click **+3% copy** on a
Godavari invoice → drag the downloaded PDF into the box.

> "It works on real documents. This PDF is a real invoice with every price raised three percent.
> Read, match, recall, decide. The agent has approved this vendor's rounding many times, but never
> three percent. So it asks."

## SCREEN 3 · The memory, made visible (1:55 – 2:15)

**Do:** Click the vendor name **Sri Venkateswara Packaging** to open the dossier. Hover over a few squares.

> "Every square is a decision stored in Hindsight. Faded ones were made under the old contract.
> On the right, the playbook is a Hindsight mental model that rewrites itself as the team decides.
> Delete the memory bank and the agent is back to day one. There are no hand-written rules."

## SCREEN 4 · The clerk answers from Band (2:15 – 2:35)

**Do:** Band desktop on the left half of the screen, the live site on the right. In the app, press
**Next invoice** until a case stops for review. Wait for the `#N needs you` message in the
ClearLedger room. In Band, tag ClearLedger and type `approve #N freight allowed under contract v1`.
Back in the app, the case closes on its own.

> "The clerk doesn't have to open our app. The agent posts the question in Band. She replies from
> her phone or desktop with a decision and a reason, and that reason goes straight into Hindsight,
> just like a decision made in the app."

---

## FACE 3 · Why it's real (2:35 – 2:45)

> "Money is never decided by the LLM. Matching is exact; memory supplies judgement; a human approves
> anything new, conflicting, outdated or large. It costs well under a rupee per invoice, it starts in
> shadow mode, and every number you saw comes from a replay you can run yourself."

## FACE 4 · Close (2:45 – 2:50)

> "ClearLedger. Every invoice exception, learned once."

*(Hold eye contact 2 seconds after the last word before stopping.)*

---

## How to record

**Face clips**
* Landscape, 1080p or 4K. Phone on a stand at eye level, or the Mac camera.
* Light in front of you (a window or lamp behind the camera), never behind you.
* Sit in front of a **plain wall** if you can: it makes background replacement much cleaner.
  Wear a top that is a different colour from the wall.
* Quiet room. Earphones with a mic are better than the laptop mic.
* Start each take with 2 seconds of silence and end with 2 seconds of silence.
  Re-do a line by just saying it again in the same take; I'll keep the last good one.

**Screen clips**
* Safari full-screen, window about 1440 × 900, light theme, nothing else open.
* Record with **Cmd + Shift + 5 → Record Selected Portion** (pick the Safari window).
* Hide the Dock and notifications (Focus → Do Not Disturb).
* Move the mouse slowly; pause on what you are talking about.

**Send me:** all clips as they come out of the camera/recorder (no editing), plus a photo or
logo you want, and the name and role to show on screen.
