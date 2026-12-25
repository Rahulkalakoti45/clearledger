// The 60-second story: plays the real agent, one caption at a time
const CHAPTER_MS = 9000;
let story = null;

const poss = (name) => (name.endsWith("s") ? `${name}'` : `${name}'s`);
const addDays = (iso, n) => { const d = new Date(iso); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10); };

// Each chapter fast-forwards the real simulation until `find` matches an invoice, opens it
// and explains it. Nothing is scripted except the captions' framing.
const CHAPTERS = [
  {
    kicker: "Day 1 · memory is empty",
    find: (c) => c.status === "RESOLVED" && c.exceptions.length && !c.exceptions.includes("DUPLICATE"),
    text: (c, d) => {
      const e = d.exception_cases[0];
      return `First ${e.type.replaceAll("_", " ").toLowerCase()} from ${c.vendor}. The agent has never seen one, so it asks. ${e.resolved_by} decides and types why. That reason goes into memory.`;
    },
    spot: ".resolved-note",
  },
  {
    kicker: "A few weeks later",
    find: (c, ctx) => c.status === "AUTO_RESOLVED" && c.date >= addDays(ctx.firstDate, 21)
      && (c.vendor_id === ctx.firstVendor || ctx.waited > 40),
    text: (c, d) => {
      const e = d.exception_cases.find((x) => x.resolved_by === "ClearLedger agent") || d.exception_cases[0];
      const n = e.precedents.filter((p) => !p.stale).length;
      return `The same kind of case again. This time the agent resolves it alone, and shows the ${n} past decisions it relied on.`;
    },
    spot: ".prec",
  },
  {
    kicker: "Then the contract changes",
    find: (c) => c.flags.includes("STALE_PRECEDENTS"),
    text: (c, d) => {
      const e = d.exception_cases.find((x) => x.decision.flags.includes("STALE_PRECEDENTS"));
      const n = e.precedents.filter((p) => p.stale).length;
      return `${poss(c.vendor)} new contract includes freight. ${n} old approvals no longer count, so the agent asks instead of paying ${rs(e.amount_at_risk)}. A plain memory would have paid.`;
    },
    spot: ".stale-note",
  },
  {
    kicker: "Price creep",
    find: (c) => c.flags.includes("DRIFT"),
    text: (c) => `${poss(c.vendor)} overcharge keeps rising, a little each time. Each invoice alone looks fine. The agent spots the trend and hands it to a human instead of approving it again.`,
    spot: ".flag.DRIFT",
  },
];

function storyUi(show) {
  $("#story").classList.toggle("hidden", !show);
  document.body.classList.toggle("story-on", show);
}

function caption(i, kicker, text) {
  $("#story-dots").innerHTML = CHAPTERS.map((_, k) => `<i class="${k < i ? "done" : k === i ? "on" : ""}"></i>`).join("");
  $("#story-kicker").textContent = kicker;
  $("#story-text").textContent = text;
}

function waitOrNext(ms) {
  return new Promise((resolve) => {
    const bar = $("#story-timer");
    bar.style.transition = "none"; bar.style.width = "0%"; void bar.offsetWidth;
    bar.style.transition = `width ${ms}ms linear`; bar.style.width = "100%";
    const t = setTimeout(done, ms);
    function done() { clearTimeout(t); story && (story.next = null); resolve(); }
    story.next = done;
  });
}

async function startStory() {
  if (story) return;
  if (state.processed > 0 && !location.search.includes("story") &&
      !confirm("The story starts from day 1 and wipes the current memory. Continue?")) return;
  story = { next: null, stopped: false };
  history.replaceState(null, "", "/app");
  $("#story-end").classList.add("hidden");
  storyUi(true);
  busy(true);
  try {
    caption(0, "Starting fresh", "Wiping memory. The agent starts on day 1 knowing nothing.");
    // 90 days in a minute: the story runs on the offline memory (same agent, same rules).
    // Live Hindsight takes ~5 s per exception, which is right for real use, not for a 60 s film.
    await api("/api/reset", { memory: "local" });
    seen.clear(); selected = null;
    await refresh();
    const ctx = { firstDate: null, firstVendor: null, waited: 0, seen: [], used: new Set() };
    for (const [i, ch] of CHAPTERS.entries()) {
      if (story.stopped) return;
      caption(i, ch.kicker, "Processing invoices…");
      // an earlier chapter may already have stepped past this moment: look back first
      let hit = ctx.seen.find((c) => !ctx.used.has(c.invoice_id) && ch.find(c, ctx)) || null;
      ctx.waited = 0;
      while (!hit && !story.stopped) {
        const res = await api("/api/step", { count: 3, autopilot: true });
        if (!res.processed.length) break;
        ctx.seen.push(...res.processed);
        hit = res.processed.find((c) => ch.find(c, ctx));
        ctx.waited += res.processed.length;
        await refresh();
      }
      if (hit) ctx.used.add(hit.invoice_id);
      if (!hit || story.stopped) continue;
      if (i === 0) { ctx.firstDate = hit.date; ctx.firstVendor = hit.vendor_id; }
      const detail = await api(`/api/cases/${encodeURIComponent(hit.invoice_id)}`);
      selected = hit.invoice_id; renderInbox();
      $("#case").innerHTML = caseHtml(detail);
      wireCase(detail);
      caption(i, ch.kicker, ch.text(hit, detail));
      const el = $(`#case ${ch.spot}`);
      if (el) { el.classList.add("spot"); el.scrollIntoView({ behavior: "smooth", block: "center" }); }
      await waitOrNext(CHAPTER_MS);
    }
    if (!story.stopped) await endStory();
  } catch (err) {
    alert("The story stopped: " + err.message);
  } finally {
    busy(false);
    storyUi(false);
    story = null;
  }
}

async function endStory() {
  const reports = await api("/api/eval").catch(() => []);
  const cl = reports.find((r) => r.mode === "clearledger"), nv = reports.find((r) => r.mode === "naive-memory");
  if (cl) { $("#end-auto").textContent = pct(cl.automation_rate); $("#end-wrong").textContent = rs(cl.wrong_approved_rupees); }
  if (nv) $("#end-naive").textContent = rs(nv.wrong_approved_rupees);
  $("#story-end").classList.remove("hidden");
}

$("#btn-story").onclick = $("#empty-story").onclick = startStory;
$("#story-next").onclick = () => story?.next?.();
$("#story-exit").onclick = () => { if (story) { story.stopped = true; story.next?.(); } };
$("#end-try").onclick = async () => {
  $("#story-end").classList.add("hidden");
  if (state.default_memory && state.memory !== state.default_memory) {
    // back to the real memory backend (Hindsight on the live site), from day 1
    busy(true);
    try { await api("/api/reset", { memory: state.default_memory }); location.reload(); }
    catch (err) { alert(err.message); busy(false); }
  }
};
$("#end-replay").onclick = () => { $("#story-end").classList.add("hidden"); location.search = "?story=1"; };
$("#story-end").onclick = (ev) => { if (ev.target.id === "story-end") $("#story-end").classList.add("hidden"); };
