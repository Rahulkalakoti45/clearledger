// ClearLedger workbench. Plain JS, no build step.
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const rs = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pct = (x) => Math.round(x * 100) + "%";

let state = null;
const seen = new Set();
const shown = {};

function tween(sel, target, fmt) {
  const el = $(sel), from = shown[sel] ?? 0;
  shown[sel] = target;
  if (from === target) { el.textContent = fmt(target); return; }
  const kpi = el.closest(".kpi");
  kpi.classList.remove("bump"); void kpi.offsetWidth; kpi.classList.add("bump");
  const t0 = performance.now(), dur = 700;
  (function tick(now) {
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = fmt(from + (target - from) * e);
    if (k < 1) requestAnimationFrame(tick);
  })(t0);
}
let selected = null;
let filter = "all";

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  return res.json();
}

function busy(on) {
  for (const id of ["#btn-next", "#btn-ff", "#btn-reset", "#btn-upload", "#btn-story"]) $(id).disabled = on;
}

function renderBand(band) {
  const chip = $("#chip-band");
  chip.hidden = !band;
  if (!band) return;
  const ok = band.status === "connected";
  const open = band.open.length;
  chip.textContent = ok ? (open ? `Band · ${open} waiting` : "Band · connected") : band.status === "starting" ? "Band · connecting" : "Band · offline";
  chip.classList.toggle("on", ok);
  chip.title = ok
    ? `Escalations go to "${band.room}" in Band for ${band.human || "your team"}. Reply there with @${band.agent} approve #N <reason>. Sent ${band.sent}, learned ${band.learned}.`
    : `Band: ${band.error || "starting"}. Escalations stay in the workbench.`;
}

async function refresh() {
  state = await api("/api/state");
  const mem = { hindsight: "Hindsight", local: "Offline memory", none: "No memory" }[state.memory] || state.memory;
  $("#chip-status").textContent = state.today ? `${mem} · day ${dayNumber(state.today)}` : `${mem} · not started`;
  $("#chip-status").classList.toggle("on", state.memory === "hindsight");
  $("#chip-status").title = `Memory: ${state.memory} · reader: ${state.llm || "deterministic parser"}` + (state.today ? ` · ${state.today}` : "");
  renderBand(state.band);
  tween("#k-processed", state.processed, (v) => `${Math.round(v)} / ${state.total}`);
  tween("#k-recent", state.recent_automation_rate, pct);
  tween("#k-review", state.needs_review, (v) => Math.round(v));
  $("#sel-memory").value = state.memory;
  renderInbox();
  if (!$("#ask-vendor").options.length) {
    $("#ask-vendor").innerHTML = state.vendors.map((v) => `<option value="${v.id}">${esc(v.name)}</option>`).join("");
  }
}

function dayNumber(iso) {
  if (!iso) return 0;
  return Math.round((new Date(iso) - new Date(state.start)) / 86400000) + 1;
}

function renderInbox() {
  const cases = state.cases.filter((c) => filter === "all" || c.status === filter);
  $("#inbox-count").textContent = `${cases.length} shown`;
  if (!state.cases.length) {
    $("#inbox").innerHTML = `<li class="inbox-empty">182 invoices are waiting in the mailroom.<br />Press <b>Next invoice</b> to start.</li>`;
    return;
  }
  $("#inbox").innerHTML = cases.map((c) => `
    <li data-id="${esc(c.invoice_id)}" class="${c.invoice_id === selected ? "sel" : ""} ${seen.has(c.invoice_id) ? "" : "new"}">
      <div class="row1"><b>${esc(c.vendor)}</b><span class="pill ${c.status}">${label(c.status)}</span></div>
      <div class="row2"><span>${esc(c.invoice_number)} · ${c.date}</span><span>${rs(c.total)}</span></div>
    </li>`).join("");
  for (const li of document.querySelectorAll("#inbox li")) li.onclick = () => openCase(li.dataset.id);
  cases.forEach((c) => seen.add(c.invoice_id));
}

const label = (s) => ({ STRAIGHT_THROUGH: "clean", AUTO_RESOLVED: "agent", NEEDS_REVIEW: "review", RESOLVED: "done" }[s] || s);

async function openCase(id) {
  selected = id;
  renderInbox();
  const c = await api(`/api/cases/${encodeURIComponent(id)}`);
  $("#case").innerHTML = caseHtml(c);
  wireCase(c);
}

function caseHtml(c) {
  const lines = c.lines.map((l) => `
    <tr><td>${esc(l.description)}<div class="muted">${esc(l.sku)} · HSN ${esc(l.hsn)}</div></td>
      <td class="num ${l.qty > l.received ? "bad" : ""}">${l.qty}</td><td class="num">${l.received}</td>
      <td class="num ${l.po_price && l.unit_price > l.po_price + 0.005 ? "bad" : ""}">${l.unit_price.toFixed(2)}</td>
      <td class="num">${l.po_price?.toFixed(2) ?? "–"}</td><td class="num">${l.gst_rate}%</td>
      <td class="num">${rs(l.amount)}</td></tr>`).join("");
  const exc = c.exception_cases.length
    ? c.exception_cases.map((e) => exceptionHtml(c, e)).join("")
    : `<div class="exc"><div class="verdict AUTO_RESOLVED"><b>Clean three-way match: goes straight to payment release.</b></div></div>`;
  return `
    <div class="case-head">
      <div><h2><a href="#" class="to-dossier" data-vendor="${esc(c.vendor_id)}" title="Open vendor dossier">${esc(c.vendor)}</a></h2>
        <div class="meta">${esc(c.invoice_number)} · ${c.date} · ${esc(c.po_number)}</div></div>
      <div class="total">${rs(c.total)}</div>
    </div>
    <details class="lines"><summary class="muted">${c.lines.length} line item${c.lines.length > 1 ? "s" : ""} · freight ${rs(c.freight)} · GST ${rs(c.tax)} · contract v${c.contract_version} · GSTIN ${esc(c.gstin)}</summary>
    <table><thead><tr><th>Item</th><th class="num">Billed qty</th><th class="num">Received</th><th class="num">Rate</th><th class="num">PO rate</th><th class="num">GST</th><th class="num">Amount</th></tr></thead>
      <tbody>${lines}</tbody></table>
    <pre class="doc">${esc(c.document_text)}</pre></details>
    ${exc}
    ${c.fraud_reported_by ? `<p class="stale-note">Reported as fraud by ${esc(c.fraud_reported_by)}. Its approval no longer counts as a precedent.</p>`
      : c.cleared ? `<details class="report"><summary class="muted">This turned out to be fraud?</summary><p class="muted small">Its approval is removed from memory. If it carries a known kind of warning sign, the agent will stop that trick at every vendor.</p><button id="btn-fraud">Report as fraud</button></details>` : ""}`;
}

function exceptionHtml(c, e) {
  const d = e.decision;
  const done = e.final !== null;
  const byAgent = e.resolved_by === "ClearLedger agent";
  const verdictClass = byAgent ? "AUTO_RESOLVED" : done ? "DONE" : "ESCALATED";
  const cited = e.precedents.filter((p) => !p.stale && p.weight > 0.05).length;
  const verdictText = byAgent
    ? `Resolved by the agent: ${e.final}${cited ? `<span class="mem-badge">✦ from ${cited} memories</span>` : ""}`
    : done ? `Resolved by ${esc(e.resolved_by)}: ${e.final}`
    : e.known_fraud ? "Stopped · this trick has been used before"
    : d.recommended ? `Needs you · agent suggests ${d.recommended}`
    : d.flags.includes("STALE_PRECEDENTS") ? "Needs you · the old precedents no longer apply"
    : d.flags.includes("MEMORY_DOWN") ? "Needs you · memory is unavailable"
    : "Needs you · nothing like this in memory yet";
  const live = e.precedents.filter((p) => !p.stale);
  const stale = e.precedents.filter((p) => p.stale);
  const row = (p) => `
      <tr class="${p.stale ? "stale" : ""}" title="${esc(p.note)}">
        <td>${p.decided_on}</td><td>${esc(p.decided_by)}</td><td>${p.resolution}</td>
        <td class="num">${p.variance_pct.toFixed(2)}%</td>
        <td class="why">${p.stale ? "old contract" : `<span class="wbar" style="width:${Math.max(4, p.weight * 70)}px"></span> ${p.weight.toFixed(2)}`}</td>
      </tr>`;
  const table = (rows) => `<table class="prec"><thead><tr><th>Date</th><th>Decided by</th><th>Outcome</th><th class="num">Variance</th><th>Weight</th></tr></thead><tbody>${rows.map(row).join("")}</tbody></table>`;
  const rest = [...live.slice(3), ...stale];
  const prec = !e.precedents.length
    ? `<p class="muted small">No past decisions for this vendor and situation yet.</p>`
    : `${stale.length ? `<p class="stale-note"><b>${stale.length}</b> older decision${stale.length > 1 ? "s" : ""} ignored: made under a contract that no longer applies.</p>` : ""}
       ${live.length ? `<h3>Relied on ${live.length > 3 ? `the top 3 of ${live.length}` : live.length} past decision${live.length > 1 ? "s" : ""}</h3>${table(live.slice(0, 3))}` : ""}
       ${rest.length ? `<details><summary class="muted">Show all ${e.precedents.length}</summary>${table(rest)}</details>` : ""}`;
  const beliefs = e.beliefs.length ? `<details><summary class="muted">What Hindsight has consolidated about this vendor</summary>${e.beliefs.map((b) => `<div class="belief">${esc(b)}</div>`).join("")}</details>` : "";
  const suggestion = d.recommended || "DISPUTE";
  const form = `
    <div class="decide" data-type="${e.type}">
      <textarea rows="2" placeholder="Why? The reason is stored and becomes the next precedent.">${esc(done ? e.note : "")}</textarea>
      <div class="btns">${["APPROVE", "HOLD", "DISPUTE", "BLOCK"].map((r) =>
        `<button data-res="${r}" class="${r === suggestion && !done ? "sugg" : ""}">${r[0] + r.slice(1).toLowerCase()}</button>`).join("")}</div>
    </div>`;
  return `
    <div class="exc">
      <div class="exc-top"><span class="exc-type">${e.type.replaceAll("_", " ").toLowerCase()}</span><span>${esc(e.summary)}</span>
        <span class="muted" style="margin-left:auto">${rs(e.amount_at_risk)} at risk</span></div>
      <div class="verdict ${verdictClass}"><b>${verdictText}</b>
        ${done && !byAgent ? "" : `<span class="conf-wrap" title="confidence">${pct(d.confidence)} <div class="conf"><div style="width:${pct(d.confidence)}"></div></div></span>`}</div>
      <div class="exc-body">
        <p class="lead-reason">${esc(d.reasons[d.reasons.length - 1] || "")}</p>
        <div class="flags">${d.flags.map((f) => `<span class="flag ${f}">${f.replaceAll("_", " ").toLowerCase()}</span>`).join("")}
          ${d.reasons.length > 1 ? `<details class="all-reasons"><summary class="muted">all reasons</summary><ul class="reasons">${d.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></details>` : ""}</div>
        ${e.memory_error ? `<p class="flag">${esc(e.memory_error)}</p>` : ""}
        ${done ? `<p class="resolved-note">“${esc(e.note)}”<span>stored in memory</span></p>` : ""}
        ${prec}${beliefs}
        ${done ? `<details><summary class="muted">Override this decision (replaces the memory)</summary>${form}</details>` : form}
      </div>
    </div>`;
}

function wireCase(c) {
  if ($("#btn-fraud")) $("#btn-fraud").onclick = async () => {
    busy(true);
    try {
      await api(`/api/cases/${encodeURIComponent(c.invoice_id)}/report-fraud`, {});
      await refresh();
      await openCase(c.invoice_id);
    } catch (err) { alert(err.message); } finally { busy(false); }
  };
  for (const a of document.querySelectorAll(".to-dossier")) a.onclick = (ev) => { ev.preventDefault(); openDossier(a.dataset.vendor); };
  for (const box of document.querySelectorAll(".decide")) {
    for (const btn of box.querySelectorAll("button")) {
      btn.onclick = async () => {
        const note = box.querySelector("textarea").value.trim() || `${btn.dataset.res} per AP review`;
        busy(true);
        try {
          await api(`/api/cases/${encodeURIComponent(c.invoice_id)}/resolve`, {
            exception_type: box.dataset.type, resolution: btn.dataset.res, note,
          });
          await refresh();
          await openCase(c.invoice_id);
        } catch (err) { alert(err.message); } finally { busy(false); }
      };
    }
  }
}

async function step(count, autopilot) {
  busy(true);
  const bar = $("#progress");
  bar.classList.remove("hidden");
  try {
    let done = 0, last = null;
    while (done < count) {
      const chunk = Math.min(autopilot ? 4 : count, count - done);
      const res = await api("/api/step", { count: chunk, autopilot });
      if (!res.processed.length) break;
      done += res.processed.length;
      last = res.processed[res.processed.length - 1];
      bar.firstElementChild.style.width = pct(done / count);
      if (autopilot) await refresh();
      if (!autopilot) break;
    }
    await refresh();
    if (last) await openCase(last.invoice_id);
  } catch (err) { alert(err.message); } finally { busy(false); bar.classList.add("hidden"); }
}

async function renderEval() {
  const reports = await api("/api/eval");
  if (!reports.length) { $("#eval").innerHTML = `<p class="muted">Run <code>clearledger eval</code> to generate the replay results.</p>`; return; }
  const colors = { stateless: "#5b6b69", "naive-memory": "#fbbf24", clearledger: "#34d399" };
  const W = 300, H = 150, n = Math.max(...reports.map((r) => r.weeks.length));
  const x = (i) => 28 + (W - 36) * (i / Math.max(n - 1, 1));
  const y = (v) => 10 + (H - 30) * (1 - v);
  const lines = reports.map((r) => `<polyline fill="none" stroke="${colors[r.mode]}" stroke-width="2.4" points="${r.weeks.map((w, i) => `${x(i)},${y(w.automation_rate)}`).join(" ")}"/>`).join("");
  const grid = [0, 0.5, 1].map((t) => `<line x1="28" x2="${W - 8}" y1="${y(t)}" y2="${y(t)}" style="stroke:var(--chart-grid)"/><text x="2" y="${y(t) + 4}" font-size="9" style="fill:var(--chart-text)">${pct(t)}</text>`).join("");
  $("#eval").innerHTML = `
    <svg viewBox="0 0 ${W} ${H}">${grid}${lines}<text x="28" y="${H - 4}" font-size="9" style="fill:var(--chart-text)">week 1</text><text x="${W - 40}" y="${H - 4}" font-size="9" style="fill:var(--chart-text)">week ${n}</text></svg>
    <table><thead><tr><th>Agent</th><th class="num">Auto</th><th class="num">Accuracy</th><th class="num">Wrongly paid</th></tr></thead><tbody>
    ${reports.map((r) => `<tr><td><span class="wbar" style="width:10px;background:${colors[r.mode]}"></span> ${r.mode}</td><td class="num">${pct(r.automation_rate)}</td><td class="num">${(r.auto_accuracy * 100).toFixed(1)}%</td><td class="num">${rs(r.wrong_approved_rupees)}</td></tr>`).join("")}
    </tbody></table>
    <p class="muted">Same 90 days of invoices. Naive memory copies the majority and gets caught by a contract change and by price creep. ClearLedger notices both.</p>`;
}

/* ---------- upload: real document -> read -> match -> recall -> decide ---------- */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function openUpload() {
  $("#upload").classList.remove("hidden");
  setStage(null);
  $("#up-error").classList.add("hidden");
  const samples = await api("/api/samples").catch(() => []);
  $("#samples").innerHTML = samples.map((s) => `
    <li><a href="/api/samples/${encodeURIComponent(s.invoice_id)}.pdf" download>
      <svg viewBox="0 0 16 16" width="13" height="13"><path d="M8 2v8M4.5 6.5L8 10l3.5-3.5M2.5 13.5h11" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
      <b>${esc(s.vendor)}</b></a><span class="muted">${esc(s.invoice_number)} · ${rs(s.total)}</span>
      <span class="hint ${s.hint === "clean" ? "" : "has"}">${esc(s.hint.replaceAll("_", " ").toLowerCase())}</span>
      <a class="tamper" href="/api/samples/${encodeURIComponent(s.invoice_id)}.pdf?overcharge=true" download title="Same invoice with every rate raised 3%, GST and totals recomputed">+3% copy</a></li>`).join("")
    || `<li class="muted">The mailroom is empty: every invoice has been processed.</li>`;
}

function setStage(name, state = "run") {
  const order = ["read", "match", "recall", "decide"];
  const at = order.indexOf(name);
  document.querySelectorAll("#pipeline li").forEach((li, i) => {
    li.className = name === null ? "" : i < at ? "ok" : i === at ? state : "";
  });
}

async function uploadFile(file) {
  if (!file) return;
  $("#up-error").classList.add("hidden");
  $("#drop").classList.add("busy");
  setStage("read");
  const call = fetch("/api/invoices/upload", { method: "POST", body: file })
    .then(async (r) => ({ ok: r.ok, body: await r.json().catch(() => ({})) }));
  // the server does all four steps in one call; walk the pipeline so people see them
  for (const s of ["match", "recall", "decide"]) { await sleep(520); setStage(s); }
  const res = await call;
  $("#drop").classList.remove("busy");
  if (!res.ok) {
    setStage("read", "fail");
    $("#up-error").textContent = res.body.detail || "Upload failed";
    $("#up-error").classList.remove("hidden");
    return;
  }
  setStage("done");
  document.querySelectorAll("#pipeline li").forEach((li) => (li.className = "ok"));
  await sleep(450);
  $("#upload").classList.add("hidden");
  await refresh();
  selected = res.body.invoice_id;
  renderInbox();
  $("#case").innerHTML = caseHtml(res.body).replace('<div class="case-head">',
    `<div class="uploaded-banner">Uploaded document · read by <b>${esc(res.body.read_by)}</b> · matched, recalled and decided in one pass</div><div class="case-head">`);
  wireCase(res.body);
}

$("#btn-upload").onclick = openUpload;
$("#upload").onclick = (ev) => { if (ev.target.id === "upload" || ev.target.classList.contains("modal-x")) $("#upload").classList.add("hidden"); };
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;
  $("#upload").classList.add("hidden");
  $("#story-end").classList.add("hidden");
  if (story) { story.stopped = true; story.next?.(); }
});
$("#file").onchange = (ev) => uploadFile(ev.target.files[0]);
$("#drop").ondragover = (ev) => { ev.preventDefault(); $("#drop").classList.add("over"); };
$("#drop").ondragleave = () => $("#drop").classList.remove("over");
$("#drop").ondrop = (ev) => { ev.preventDefault(); $("#drop").classList.remove("over"); uploadFile(ev.dataTransfer.files[0]); };

/* ---------- vendor dossier: what memory knows, built from recall + mental model ---------- */
const OUTCOME_CLASS = { APPROVE: "ok", HOLD: "hold", DISPUTE: "bad", BLOCK: "bad" };

async function openDossier(vendorId) {
  selected = null; renderInbox();
  $("#ask-vendor").value = vendorId;
  $("#case").innerHTML = `<div class="dossier loading"><p class="muted">Recalling everything about this vendor…</p></div>`;
  let d;
  try { d = await api(`/api/vendors/${encodeURIComponent(vendorId)}/dossier`); }
  catch (err) { $("#case").innerHTML = `<div class="dossier"><p class="up-error">${esc(err.message)}</p></div>`; return; }
  const t = d.totals;
  const types = d.types.map((ty) => `
    <div class="dtype">
      <div class="dtype-head">
        <div><b>${esc(ty.exception_type.replaceAll("_", " ").toLowerCase())}</b>
          <span class="muted">${ty.count} decisions</span></div>
        <span class="status ${ty.status}">${ty.status === "autonomous" ? "✦ agent handles this" : "still learning"}</span>
      </div>
      <div class="share"><div style="width:${pct(ty.agent_share)}"></div></div>
      <div class="muted small">${pct(ty.agent_share)} decided by the agent · ${Object.entries(ty.outcomes).map(([k, v]) => `${v} ${k.toLowerCase()}`).join(" · ")}</div>
      <div class="dots">${ty.decisions.map((x, i) => `<span class="dot ${OUTCOME_CLASS[x.resolution]} ${x.decided_by === "ClearLedger agent" ? "agent" : "human"} ${x.stale ? "stale" : ""}" style="animation-delay:${i * 18}ms"
        title="${esc(`${x.date} · ${x.invoice_number} · ${x.resolution} by ${x.decided_by}${x.variance_pct != null ? ` · ${x.variance_pct.toFixed(2)}%` : ""} · contract v${x.contract_version}${x.stale ? " (outdated)" : ""}\n${x.note}`)}"></span>`).join("")}</div>
      ${ty.habit ? `<blockquote>“${esc(ty.habit)}”<cite>the latest human reason the agent imitates</cite></blockquote>` : ""}
    </div>`).join("");
  const contracts = d.contracts.map((c) => `<li><b>v${c.version}</b> from ${c.effective_from}${c.freight_included ? " · freight included" : ""}<div class="muted small">${esc(c.notes)}</div></li>`).join("");
  $("#case").innerHTML = `
    <div class="dossier">
      <p class="eyebrow">Vendor dossier · as of ${d.as_of}</p>
      <div class="case-head"><div><h2>${esc(d.vendor.name)}</h2>
        <div class="meta">GSTIN ${esc(d.vendor.gstin)} · ${esc(d.vendor.state)} · ${esc(d.vendor.category)} · built live from Hindsight recall, nothing cached</div></div></div>
      <div class="dstats">
        <div><span>${t.decisions}</span><label>decisions remembered</label></div>
        <div><span>${t.decisions ? pct(t.by_agent / t.decisions) : "0%"}</span><label>made by the agent</label></div>
        <div><span>${rs(t.rupees_at_risk)}</span><label>variance reviewed</label></div>
        <div><span>${t.clerks.length}</span><label>clerks taught it</label></div>
      </div>
      ${d.types.length ? `<div class="legend small muted"><span class="dot ok"></span>approve <span class="dot hold"></span>hold <span class="dot bad"></span>dispute/block <span class="dot ok agent"></span>agent (ringed) <span class="dot ok stale"></span>outdated contract</div>${types}`
        : `<p class="muted">Nothing remembered yet. Process some of this vendor's invoices first.</p>`}
      <div class="dgrid">
        <div><h3>Contract history</h3><ul class="contracts">${contracts || "<li class='muted'>No contract yet</li>"}</ul></div>
        <div><h3>Playbook <span class="muted small">Hindsight mental model</span></h3><div id="playbook" class="answer thinking">Asking Hindsight for the playbook…</div></div>
      </div>
    </div>`;
  api(`/api/vendors/${encodeURIComponent(vendorId)}/playbook`)
    .then((r) => { $("#playbook").textContent = r.text; })
    .catch((err) => { $("#playbook").textContent = err.message; })
    .finally(() => $("#playbook")?.classList.remove("thinking"));
}

$("#btn-dossier").onclick = () => openDossier($("#ask-vendor").value);

/* ---------- right panel tabs ---------- */
for (const t of document.querySelectorAll(".tabs button")) {
  t.onclick = () => {
    document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", b === t));
    $("#tab-ask").classList.toggle("hidden", t.dataset.tab !== "ask");
    $("#tab-proof").classList.toggle("hidden", t.dataset.tab !== "proof");
  };
}

/* ---------- the 60-second story: plays the real agent, one caption at a time ---------- */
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

$("#btn-next").onclick = $("#empty-next").onclick = () => step(1, false);
$("#btn-ff").onclick = () => step(28, true);
$("#btn-reset").onclick = async () => {
  if (!confirm(`Start over with "${$("#sel-memory").value}" memory? This wipes the memory bank.`)) return;
  busy(true);
  try { await api("/api/reset", { memory: $("#sel-memory").value }); location.reload(); }
  catch (err) { alert(err.message); } finally { busy(false); }
};
$("#btn-ask").onclick = async () => {
  $("#ask-a").textContent = "Thinking with Hindsight reflect…";
  $("#ask-a").classList.add("thinking");
  try {
    const r = await api("/api/ask", { question: $("#ask-q").value, vendor_id: $("#ask-vendor").value });
    $("#ask-a").textContent = r.answer;
  } catch (err) { $("#ask-a").textContent = err.message; }
  $("#ask-a").classList.remove("thinking");
};
for (const b of document.querySelectorAll(".filters button")) {
  b.onclick = () => {
    filter = b.dataset.filter;
    document.querySelectorAll(".filters button").forEach((x) => x.classList.toggle("on", x === b));
    renderInbox();
  };
}

refresh()
  .then(() => { if (new URLSearchParams(location.search).has("story")) startStory(); })
  .catch((err) => alert("Could not reach the API: " + err.message));
if ($("#empty-helix")) MemoryHelix($("#empty-helix"), { centerX: 0.78, centerY: 0.5, scale: 1.05, particles: 1300, interactive: false });
renderEval();

// With Band on, a clerk can decide a case from the Band room: pick that up here.
setInterval(async () => {
  if (!state?.band || story || document.hidden || $("#btn-next").disabled) return;
  const before = state.band.learned;
  await refresh().catch(() => {});
  if (state.band && state.band.learned !== before) {
    if (selected) openCase(selected).catch(() => { selected = null; renderInbox(); });
  }
}, 5000);
